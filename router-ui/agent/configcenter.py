import copy
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

from .vendor import yaml

MASK = "********"
SENSITIVE_KEYS = {
    "password",
    "passwd",
    "uuid",
    "secret",
    "token",
    "api-token",
    "api_token",
    "private-key",
    "private_key",
    "public-key",
    "public_key",
    "pre-shared-key",
    "psk",
    "short-id",
    "short_id",
    "auth",
    "auth-str",
    "auth_str",
    "obfs-password",
    "obfs_password",
    "authentication",
    "authorization",
    "users",
    "user",
}
RESTART_KEYS = {
    "port",
    "socks-port",
    "mixed-port",
    "redir-port",
    "tproxy-port",
    "allow-lan",
    "bind-address",
    "authentication",
    "skip-auth-prefixes",
    "external-controller",
    "external-controller-cors",
    "external-controller-tls",
    "external-controller-unix",
    "external-controller-pipe",
    "external-ui",
    "external-ui-name",
    "external-ui-url",
    "external-doh-server",
    "listeners",
    "tun",
}
RESTART_LABELS = {
    "port": "HTTP 代理端口",
    "socks-port": "SOCKS 代理端口",
    "mixed-port": "混合代理端口",
    "redir-port": "透明代理 REDIRECT 端口",
    "tproxy-port": "透明代理 TPROXY 端口",
    "allow-lan": "允许局域网连接",
    "bind-address": "绑定地址",
    "authentication": "代理认证",
    "skip-auth-prefixes": "跳过认证网段",
    "external-controller": "外部控制 API 地址",
    "external-controller-cors": "控制 API CORS",
    "external-controller-tls": "HTTPS 控制 API",
    "external-controller-unix": "Unix Socket 控制 API",
    "external-controller-pipe": "NamedPipe 控制 API",
    "external-ui": "外部 UI 目录",
    "external-ui-name": "外部 UI 名称",
    "external-ui-url": "外部 UI 下载地址",
    "external-doh-server": "API 端口 DoH 服务",
    "listeners": "入站 listeners",
    "tun": "TUN 模式",
}
BUILTIN_TARGETS = {
    "DIRECT",
    "REJECT",
    "REJECT-DROP",
    "PASS",
    "COMPATIBLE",
    "GLOBAL",
}
REMOVED_FIELDS = {
    "global-client-fingerprint": {
        "replacement": "在节点上设置 client-fingerprint",
        "removed_in": "v1.19.33",
    },
}
DEPRECATED_FIELDS = {
    "sniffing": "旧 Clash 嗅探写法，改用 sniffer 段",
    "experimental.ignore-resolve-fail": "旧实验字段，1.19.x 不建议使用",
}
OPTIONAL_TOP_FIELDS = [
    "geodata-loader",
    "external-controller-cors",
    "external-doh-server",
    "geo-auto-update",
    "geo-update-interval",
    "etag-support",
    "disable-keep-alive",
    "interface-name",
    "routing-mark",
]


def _doc(
    path,
    label,
    typ="string",
    desc="",
    effect="",
    reload="hot",
    default=None,
    options=None,
    status="supported",
    since="≤v1.19.33",
    suggest=False,
    sensitive=False,
):
    return {
        "path": path,
        "label": label,
        "type": typ,
        "desc": desc,
        "effect": effect,
        "reload": reload,
        "default": default,
        "options": options,
        "status": status,
        "since": since,
        "suggest": bool(suggest),
        "sensitive": bool(sensitive),
    }


def _build_docs():
    docs = {}

    def add(*items):
        for item in items:
            docs[item["path"]] = item

    add(
        _doc(
            "mode",
            "运行模式",
            "select",
            "内核的分流工作模式。rule=按规则分流，global=全部走 GLOBAL 组，direct=全部直连。",
            "改错会让所有流量走错出口；路由器建议保持 rule。",
            default="rule",
            options=["rule", "global", "direct"],
        ),
        _doc(
            "log-level",
            "日志级别",
            "select",
            "内核控制台日志详细程度；只影响日志输出，不影响分流。",
            "warning/info 适合排查；debug 会产生大量日志占用空间。",
            default="warning",
            options=["silent", "error", "warning", "info", "debug"],
        ),
        _doc(
            "ipv6",
            "启用 IPv6",
            "bool",
            "是否允许 mihomo 处理 IPv6 流量。",
            "关闭可能影响现有 IPv6 访问；路由器当前为开启。",
            default=True,
        ),
        _doc(
            "port",
            "HTTP 代理端口",
            "int",
            "HTTP 代理端口；本机 mosdns、LAN 手动代理会使用。",
            "修改端口需要重启内核，且 iptables/脚本可能仍指向旧端口，建议不要动。",
            reload="restart",
            default=7890,
        ),
        _doc(
            "socks-port",
            "SOCKS5 代理端口",
            "int",
            "SOCKS5 代理端口；mosdns 的 ECS 依赖它无认证可用。",
            "修改需要重启，且 mosdns 可能仍连旧端口，建议不要动。",
            reload="restart",
            default=7891,
        ),
        _doc(
            "mixed-port",
            "混合端口",
            "int",
            "HTTP+SOCKS 共用端口；0 表示关闭。当前使用独立端口，保持 0。",
            "修改需要重启。",
            reload="restart",
            default=0,
        ),
        _doc(
            "redir-port",
            "REDIRECT 透明代理端口",
            "int",
            "iptables REDIRECT 流量进入的内核端口。",
            "修改需要重启，且防火墙规则依赖当前端口，禁止随意修改。",
            reload="restart",
            default=7899,
        ),
        _doc(
            "tproxy-port",
            "TPROXY 透明代理端口",
            "int",
            "iptables TPROXY（UDP）流量进入的内核端口。",
            "修改需要重启，且防火墙规则依赖当前端口，禁止随意修改。",
            reload="restart",
            default=7895,
        ),
        _doc(
            "allow-lan",
            "允许局域网连接",
            "bool",
            "是否允许局域网其他设备使用代理端口。",
            "关闭会导致 LAN 设备和 mosdns 无法走代理。",
            reload="restart",
            default=True,
        ),
        _doc(
            "bind-address",
            "监听绑定地址",
            "string",
            "代理端口绑定的地址；* 表示所有网卡。",
            "修改需要重启，写错可能导致 LAN 设备连不上代理。",
            reload="restart",
            default="*",
        ),
        _doc(
            "authentication",
            "代理用户认证",
            "list",
            "要求连接代理端口的客户端提供用户名:密码；skip-auth-prefixes 网段可跳过。",
            "修改需要重启；清空会让代理端口对 LAN 无认证开放。",
            reload="restart",
            sensitive=True,
        ),
        _doc(
            "skip-auth-prefixes",
            "跳过认证网段",
            "list",
            "这些 CIDR 网段访问代理端口时不需要用户名密码。",
            "修改需要重启；格式必须是带掩码的 CIDR（如 10.10.10.0/24）。",
            reload="restart",
            default=["127.0.0.1/32", "::1/128"],
        ),
        _doc(
            "external-controller",
            "外部控制 API 监听",
            "string",
            "mihomo REST API 监听地址，面板/调度器/脚本通过它控制内核。",
            "修改需要重启；改错会让智能调度和 UI 失联，当前为 0.0.0.0:9090。",
            reload="restart",
            default="127.0.0.1:9090",
        ),
        _doc(
            "external-controller-cors",
            "控制 API 跨域设置",
            "object",
            "配置 REST API 的 CORS 允许来源和私有网络访问，供浏览器跨域调用 9090 API。",
            "可选字段；仅影响浏览器跨域请求，不影响代理转发。",
            reload="restart",
            suggest=True,
        ),
        _doc(
            "external-ui",
            "外部 UI 目录",
            "string",
            "metacubexd 等静态面板所在目录，由 mihomo 在 API 端口 /ui 路径提供。",
            "修改需要重启；改错会导致 http://10.10.10.1:9090/ui/ 打不开。",
            reload="restart",
            default="/cus/mihomo/ui",
        ),
        _doc(
            "external-ui-name",
            "外部 UI 名称",
            "string",
            "把 UI 挂到 /ui/<name> 子路径。",
            "可选；一般不需要设置。",
            reload="restart",
            suggest=True,
        ),
        _doc(
            "external-ui-url",
            "外部 UI 下载地址",
            "string",
            "mihomo 更新 external-ui 时使用的下载地址。",
            "可选；不会自动下载，除非手动触发更新。",
            reload="restart",
        ),
        _doc(
            "external-doh-server",
            "API 端口 DoH 服务",
            "string",
            "在 REST API 端口上开放 DoH 服务路径（如 /dns-query）。",
            "可选；当前已经有 mosdns，开启会造成多套 DNS 入口，不建议。",
            reload="restart",
            suggest=True,
        ),
        _doc(
            "unified-delay",
            "统一延迟",
            "bool",
            "统一延迟测速口径（计入握手等往返），让不同协议延迟更可比较。",
            "影响调度器采集的延迟数据；当前开启。",
            default=True,
        ),
        _doc(
            "tcp-concurrent",
            "TCP 并发",
            "bool",
            "同时尝试域名解析出的多个 IP，取最先成功的连接，提高连接成功率。",
            "可能增加短时连接数；当前开启。",
            default=True,
        ),
        _doc(
            "find-process-mode",
            "进程匹配模式",
            "select",
            "规则按进程名匹配的模式；路由器没有本机进程分流需求。",
            "off 降低开销，路由器推荐 off。",
            default="off",
            options=["always", "strict", "off"],
        ),
        _doc(
            "keep-alive-interval",
            "TCP KeepAlive 间隔（秒）",
            "int",
            "TCP 保活探测间隔秒数。",
            "移动设备可调小省电；路由器当前 60。",
            default=60,
        ),
        _doc(
            "keep-alive-idle",
            "TCP KeepAlive 空闲（秒）",
            "int",
            "连接空闲多久后开始保活探测。",
            "当前 300。",
            default=300,
        ),
        _doc(
            "disable-keep-alive",
            "禁用 TCP KeepAlive",
            "bool",
            "完全禁用 TCP 保活；部分移动端启用后省电。",
            "可选；路由器一般无需开启。",
            default=False,
            suggest=True,
        ),
        _doc(
            "geodata-loader",
            "GEO 数据加载模式",
            "select",
            "GeoIP/GeoSite 数据加载方式；memconservative 针对低内存设备优化。",
            "路由器内存有限，memconservative 更稳；当前默认行为相同。",
            default="memconservative",
            options=["standard", "memconservative"],
            suggest=True,
        ),
        _doc(
            "geodata-mode",
            "GEOIP 使用 DAT",
            "bool",
            "true 使用 geoip.dat，false 使用 mmdb。",
            "当前使用默认 mmdb/其他数据；随意改会影响规则匹配。",
        ),
        _doc(
            "geo-auto-update",
            "自动更新 GEO",
            "bool",
            "定时下载更新 GeoIP/GeoSite 数据。",
            "可选；你已有规则更新脚本，建议关闭以免重复覆盖。",
            default=False,
            suggest=True,
        ),
        _doc(
            "geo-update-interval",
            "GEO 更新间隔（小时）",
            "int",
            "geo-auto-update 开启时的更新周期（小时）。",
            "可选；只在自动更新开启时有效。",
            default=24,
            suggest=True,
        ),
        _doc(
            "geox-url",
            "GEO 数据下载地址",
            "object",
            "mmdb/geoip/geosite/asn 数据下载源。",
            "改错会导致 GEO 规则失效或更新失败；当前已有可用地址。",
        ),
        _doc(
            "etag-support",
            "ETag 缓存支持",
            "bool",
            "下载外部规则/提供商时使用 ETag，减少重复下载。",
            "默认 true，一般无需修改。",
            default=True,
            suggest=True,
        ),
        _doc(
            "profile",
            "缓存与会话保存",
            "object",
            "控制选中节点、FakeIP 映射等跨重启保存。",
            "关闭后重启内核会丢失手动选择和 FakeIP 映射；路由器建议保持开启。",
        ),
        _doc(
            "profile.store-selected",
            "保存手动选择",
            "bool",
            "重启内核后记住各策略组最后选择的节点。",
            "关闭会让重启后组回到第一个节点，可能影响智能调度当前节点。",
            default=True,
        ),
        _doc(
            "profile.store-fake-ip",
            "保存 FakeIP 映射",
            "bool",
            "重启后保留域名到 FakeIP 的映射。",
            "关闭后客户端需要重新解析域名；一般保持开启。",
            default=True,
        ),
        _doc(
            "hosts",
            "hosts 映射",
            "object",
            "自定义域名到 IP 的静态解析。",
            "可选；写错会让指定域名解析到错误 IP。",
        ),
        _doc(
            "ntp",
            "NTP 时间同步",
            "object",
            "mihomo 内置 NTP 校时配置。",
            "可选；路由器系统已有 ntpd，一般不需要。",
        ),
        _doc(
            "tun",
            "TUN 模式",
            "object",
            "虚拟网卡入站模式；当前路由器用 REDIRECT/TPROXY，未启用 TUN。",
            "修改需要重启；启用可能与现有 iptables 透明代理冲突，建议保持关闭。",
            reload="restart",
        ),
        _doc(
            "interface-name",
            "出站绑定接口",
            "string",
            "全局出站连接绑定指定网卡（Linux）。",
            "可选；当前已有专门 direct 节点绑定 br-lan，不建议全局设置，写错可能断网。",
            suggest=True,
        ),
        _doc(
            "routing-mark",
            "出站路由标记",
            "int",
            "为 Linux 出站连接设置 fwmark，供策略路由使用。",
            "可选；与系统策略路由相关，随意改可能导致回环或断流。",
            suggest=True,
        ),
        _doc(
            "global-client-fingerprint",
            "全局客户端指纹（已移除）",
            "string",
            "旧版本全局 TLS 指纹字段。",
            "1.19.33 已移除，会报错；请删除并改为节点级 client-fingerprint。",
            status="removed",
            since="<v1.19.33",
        ),
        _doc(
            "sniffing",
            "旧嗅探字段（已废弃）",
            "object",
            "旧 Clash 的嗅探开关写法。",
            "mihomo 使用 sniffer 段；旧写法不保证生效，请删除。",
            status="deprecated",
        ),
        _doc(
            "experimental",
            "实验性配置",
            "object",
            "历史实验字段容器。",
            "其中的旧字段（如 ignore-resolve-fail）1.19.x 不保证生效。",
            status="deprecated",
        ),
        # DNS
        _doc(
            "dns",
            "DNS 配置",
            "object",
            "mihomo 内置 DNS 服务与 FakeIP 配置；当前 DNS 实际主要由 mosdns 接管。",
            "改错会直接影响域名解析和 FakeIP，可能断网；改前务必校验。",
        ),
        _doc(
            "dns.enable",
            "启用内置 DNS",
            "bool",
            "是否启用 mihomo 的 DNS 模块（当前监听 127.0.0.1:7874 供 mosdns 使用）。",
            "关闭会破坏 FakeIP 与 mosdns 依赖。",
            default=True,
        ),
        _doc(
            "dns.listen",
            "DNS 监听地址",
            "string",
            "内置 DNS 监听地址和端口。",
            "修改需要同步 mosdns 配置，否则 DNS 链路断裂。",
            default="127.0.0.1:7874",
        ),
        _doc(
            "dns.ipv6",
            "DNS 解析 IPv6",
            "bool",
            "是否处理 AAAA 解析并返回 IPv6/FakeIPv6。",
            "关闭可能影响 IPv6 访问。",
            default=True,
        ),
        _doc(
            "dns.enhanced-mode",
            "DNS 增强模式",
            "select",
            "fake-ip 返回假地址由内核还原域名；redir-host 返回真实地址。",
            "当前 mosdns/FakeIP 体系依赖 fake-ip；改 redir-host 会破坏现有链路。",
            default="fake-ip",
            options=["fake-ip", "redir-host"],
        ),
        _doc(
            "dns.fake-ip-range",
            "FakeIP IPv4 网段",
            "string",
            "FakeIP 使用的 IPv4 地址池；iptables/路由依赖该网段。",
            "与当前 sing-box/mosdns 约定相关（28.0.0.0/8），不建议修改。",
            default="198.18.0.0/15",
        ),
        _doc(
            "dns.fake-ip-range6",
            "FakeIP IPv6 网段",
            "string",
            "FakeIP 使用的 IPv6 地址池（当前 2001:2::/64）。",
            "修改需要同步防火墙/客户端设置。",
            default="2001:2::/64",
        ),
        _doc(
            "dns.fake-ip-ttl",
            "FakeIP TTL（秒）",
            "int",
            "FakeIP 应答的 TTL。",
            "太小会增加解析请求；当前 1。",
            default=1,
        ),
        _doc(
            "dns.fake-ip-filter-mode",
            "FakeIP 过滤模式",
            "select",
            "blacklist=列表内域名不返回 FakeIP；whitelist=仅列表内返回 FakeIP。",
            "改错会导致局域网/时间同步/NTP 等域名解析异常。",
            default="blacklist",
            options=["blacklist", "whitelist"],
        ),
        _doc(
            "dns.fake-ip-filter",
            "FakeIP 过滤域名列表",
            "list",
            "不走 FakeIP 的域名模式（LAN、NTP、微信本地域名等）。",
            "删除条目可能导致对应域名被 FakeIP 化而访问失败或依赖解析异常。",
        ),
        _doc(
            "dns.default-nameserver",
            "默认 DNS（解析 DoH 服务器）",
            "list",
            "仅用于解析其他 DNS 服务器域名，必须是纯 IP/CIDR。",
            "写域名会验证失败；当前 127.0.0.1/32。",
        ),
        _doc(
            "dns.nameserver",
            "主 DNS 上游",
            "list",
            "默认域名查询使用的上游 DNS；当前指向 mosdns 127.0.0.1:8888。",
            "改错会绕过 mosdns 或导致无法解析。",
        ),
        _doc(
            "dns.direct-nameserver",
            "DIRECT 出口域名 DNS",
            "list",
            "命中 DIRECT 的域名使用该 DNS 解析。",
            "当前指向 mosdns 8888；改动影响直连域名解析。",
        ),
        _doc(
            "dns.proxy-server-nameserver",
            "节点域名 DNS",
            "list",
            "解析代理节点服务器域名使用的 DNS（当前 mosdns 7777，避免泄露）。",
            "删掉可能让节点域名走公共 DNS 或解析失败。",
        ),
        _doc(
            "dns.respect-rules",
            "DNS 遵循规则",
            "bool",
            "DNS 查询是否遵循 rules 中的分流规则选择出口。",
            "当前 false；改动可能改变解析路径和出口。",
            default=False,
        ),
        _doc(
            "dns.prefer-h3",
            "DNS 优先 HTTP/3",
            "bool",
            "DoH 服务器优先使用 HTTP/3。",
            "对 127.0.0.1 本地 DNS 无意义；保持 false。",
            default=False,
        ),
        _doc(
            "dns.use-hosts",
            "使用 hosts",
            "bool",
            "DNS 解析时使用配置中的 hosts。",
            "当前 false；开启需同时配置 hosts。",
            default=False,
        ),
        _doc(
            "dns.use-system-hosts",
            "使用系统 hosts",
            "bool",
            "读取路由器系统 /etc/hosts。",
            "当前 false；一般不需要。",
            default=False,
        ),
        _doc(
            "dns.cache-algorithm",
            "DNS 缓存算法",
            "select",
            "DNS 缓存淘汰算法 arc 或 lru。",
            "当前 arc；一般无需修改。",
            default="arc",
            options=["arc", "lru"],
        ),
        _doc(
            "dns.direct-nameserver-follow-policy",
            "直连 DNS 遵循策略",
            "bool",
            "direct-nameserver 是否遵循 nameserver-policy。",
            "可选；开启后 per-domain 策略也会作用于直连域名解析。",
            default=False,
            suggest=True,
        ),
        _doc(
            "dns.nameserver-policy",
            "域名指定 DNS 上游",
            "object",
            "按域名后缀指定使用哪个 DNS 上游（如特殊内网域名）。",
            "可选；写错会让指定域名解析异常。",
            suggest=True,
        ),
        _doc(
            "dns.proxy-server-nameserver-policy",
            "节点域名指定 DNS",
            "object",
            "按域名指定解析代理节点域名的 DNS。",
            "可选；多机场节点域名需要不同 DNS 时使用。",
            suggest=True,
        ),
        _doc(
            "dns.fallback",
            "Fallback DNS",
            "list",
            "备用 DNS 上游，配合 fallback-filter 防止污染。",
            "可选；当前由 mosdns 负责分流，不建议叠加 fallback。",
            suggest=True,
        ),
        _doc(
            "dns.fallback-filter",
            "Fallback 过滤规则",
            "object",
            "判断哪些解析结果需要交给 fallback 的过滤设置。",
            "可选；与 fallback 搭配使用。",
        ),
        # sniffer
        _doc(
            "sniffer",
            "域名嗅探",
            "object",
            "从连接内容中嗅探域名（TLS SNI/HTTP Host/QUIC），让纯 IP 连接也能匹配域名规则。",
            "当前关闭；启用会增加少量 CPU 开销并可能影响部分连接。",
        ),
        _doc(
            "sniffer.enable",
            "启用嗅探",
            "bool",
            "是否启用 TLS/HTTP/QUIC 嗅探。",
            "当前 false；开启前建议确认规则依赖和性能。",
            default=False,
        ),
        _doc(
            "sniffer.override-destination",
            "覆盖目标地址",
            "bool",
            "嗅探到域名后是否用域名覆盖目标地址重新路由。",
            "开启可能改变分流结果；当前 false。",
            default=False,
        ),
        _doc(
            "sniffer.force-dns-mapping",
            "强制 DNS 映射",
            "bool",
            "强制对 DNS 映射的 IP 进行嗅探。",
            "当前 true；一般保持。",
            default=True,
        ),
        _doc(
            "sniffer.parse-pure-ip",
            "解析纯 IP 连接",
            "bool",
            "对直接连接 IP（无域名）的流量也尝试嗅探。",
            "当前 true。",
            default=True,
        ),
        _doc(
            "sniffer.sniff",
            "嗅探协议与端口",
            "object",
            "各协议嗅探端口范围（HTTP/TLS/QUIC）。",
            "端口写错会导致对应协议无法嗅探。",
        ),
        _doc(
            "sniffer.skip-domain",
            "跳过嗅探域名",
            "list",
            "不进行嗅探的域名模式（如 Mijia Cloud、Apple 推送）。",
            "删除可能造成部分局域网设备识别异常。",
        ),
        _doc(
            "sniffer.skip-src-address",
            "跳过嗅探源网段",
            "list",
            "这些源 IP 网段不嗅探；必须是 CIDR 字符串列表。",
            "可选；只有当启用嗅探时才生效。",
            suggest=True,
        ),
        _doc(
            "sniffer.skip-dst-address",
            "跳过嗅探目标网段",
            "list",
            "这些目标 IP 网段不嗅探；必须是 CIDR 字符串列表。",
            "可选；只有当启用嗅探时才生效。",
            suggest=True,
        ),
        # sections
        _doc(
            "proxy-providers",
            "代理提供商集合",
            "object",
            "机场/自建提供商的订阅源或本地文件；每个条目会按名称生成提供商。",
            "订阅 URL/密码属敏感信息；修改 URL/path 可能导致提供商加载失败。",
        ),
        _doc(
            "proxy-providers[].type",
            "提供商类型",
            "select",
            "http=从 URL 下载；file=读取本地文件。",
            "改错会加载失败。",
            default="http",
            options=["http", "file"],
        ),
        _doc(
            "proxy-providers[].url",
            "订阅地址",
            "string",
            "HTTP 类型提供商的订阅 URL（敏感，不回显）。",
            "写错会导致更新失败、节点列表为空。",
            sensitive=True,
        ),
        _doc(
            "proxy-providers[].path",
            "缓存文件路径",
            "string",
            "提供商节点缓存文件相对路径（相对配置目录）。",
            "改错会让新缓存写到别处，旧缓存失效。",
        ),
        _doc(
            "proxy-providers[].interval",
            "更新间隔（秒）",
            "int",
            "自动重新下载订阅的间隔秒数；3600=每小时。",
            "太短增加请求和 CPU；太长节点更新慢。",
            default=3600,
        ),
        _doc(
            "proxy-providers[].proxy",
            "下载走代理",
            "string",
            "下载订阅时使用的出口（DIRECT 或策略组名）。",
            "当前 DIRECT；订阅被墙时可改为可用组。",
            default="DIRECT",
        ),
        _doc(
            "proxy-providers[].header",
            "下载请求头",
            "object",
            "下载订阅时附加的 HTTP 头（如 User-Agent）。",
            "机场按 UA 返回不同格式，改错可能拿到空订阅。",
        ),
        _doc(
            "proxy-providers[].health-check",
            "健康检查",
            "object",
            "提供商节点的测速 URL、间隔和 lazy（未被使用时是否跳过）。",
            "interval/lazy 直接影响调度器可用样本和延迟；和设置里的数据新鲜度要协调。",
        ),
        _doc(
            "proxy-providers[].override",
            "节点覆盖/改名",
            "object",
            "对提供商节点统一改名/加前缀（如 additional-prefix）。",
            "改名会影响规则/调度器对节点名的引用。",
        ),
        _doc(
            "proxy-providers[].filter",
            "包含节点正则",
            "string",
            "只保留名称匹配该正则的节点。",
            "可选；写错会导致提供商节点为空。",
            suggest=True,
        ),
        _doc(
            "proxy-providers[].exclude-filter",
            "排除节点正则",
            "string",
            "排除名称匹配该正则的节点。",
            "可选；写错可能误删节点。",
            suggest=True,
        ),
        _doc(
            "proxy-providers[].exclude-type",
            "排除节点类型",
            "string",
            "排除某些协议类型的节点（正则）。",
            "可选。",
            suggest=True,
        ),
        _doc(
            "proxies",
            "手动节点列表",
            "list",
            "直接写在配置里的节点（当前只有 tolan 直连回家节点）。",
            "节点凭据敏感；新增/修改要确保协议字段完整。",
        ),
        _doc("proxies[].name", "节点名称", "string", "节点在策略组和规则里的名称。", "改名会影响引用它的策略组/规则/调度器。"),
        _doc("proxies[].type", "协议类型", "string", "节点协议（ss/vmess/vless/trojan/hysteria2/direct 等）。", "必须与其余字段匹配，写错校验失败。"),
        _doc("proxies[].server", "服务器地址", "string", "节点服务器域名或 IP。", "写错无法连接。"),
        _doc("proxies[].port", "服务器端口", "int", "节点服务器端口。", "写错无法连接。"),
        _doc("proxies[].password", "密码", "string", "部分协议的连接密码。", "敏感；不回显。", sensitive=True),
        _doc("proxies[].uuid", "UUID", "string", "vmess/vless 等协议的 UUID。", "敏感；不回显。", sensitive=True),
        _doc("proxies[].cipher", "加密方式", "string", "ss 加密方式或 vmess 加密方式。", "协议两端必须一致。"),
        _doc("proxies[].tls", "启用 TLS", "bool", "是否使用 TLS 连接节点。", "与节点服务端配置一致。"),
        _doc("proxies[].sni", "SNI", "string", "TLS 握手使用的服务器名称。", "部分节点必须正确填写。"),
        _doc("proxies[].skip-cert-verify", "跳过证书校验", "bool", "是否忽略节点 TLS 证书错误。", "开启会降低安全性但可连接自签证书节点。"),
        _doc("proxies[].network", "传输网络", "string", "tcp/ws/grpc/h2/http 等传输层。", "必须与服务端一致。"),
        _doc("proxies[].udp", "启用 UDP", "bool", "该节点是否转发 UDP。", "影响游戏/QUIC/语音等。"),
        _doc("proxies[].client-fingerprint", "客户端 TLS 指纹", "string", "节点级 TLS 指纹（1.19.33 要求写在这里，而非全局）。", "可选。"),
        _doc("proxies[].interface-name", "绑定接口", "string", "该节点连接绑定到指定网卡（如 br-lan）。", "写错可能导致连接不通或绕过代理。"),
        _doc("proxies[].dialer-proxy", "前置代理", "string", "链式代理：该节点通过指定代理/组连接。", "写错会导致节点不可用。"),
        _doc("proxies[].flow", "流控", "string", "vless 的 flow（如 xtls-rprx-vision）。", "必须与服务端一致。"),
        _doc("proxies[].reality-opts", "REALITY 选项", "object", "REALITY 握手参数。", "敏感/协议参数，必须与服务端一致。"),
        _doc(
            "proxy-groups",
            "策略组列表",
            "list",
            "策略组决定流量最终走哪个节点/子组；智能调度会按组名和组成员切换。",
            "组名和成员被调度规则/候选池引用，改名/删除前请查看影响提示。",
        ),
        _doc(
            "proxy-groups[].name",
            "策略组名称",
            "string",
            "策略组的唯一名称；规则、调度器、候选池按此名称引用。",
            "改名会影响规则、调度规则、候选池和集合引用。",
        ),
        _doc(
            "proxy-groups[].type",
            "策略组类型",
            "select",
            "select=手动选择；url-test=自动测速选最低延迟；fallback=按顺序故障转移；load-balance=负载均衡。",
            "改类型会改变组成员选择逻辑，调度器只对 select 类组做手动/规则切换。",
            default="select",
            options=["select", "url-test", "fallback", "load-balance"],
        ),
        _doc(
            "proxy-groups[].proxies",
            "组成员",
            "list",
            "直接引用的节点名、子组名或内置策略（DIRECT/REJECT）。",
            "引用不存在的名称会校验失败。",
        ),
        _doc(
            "proxy-groups[].use",
            "引用提供商",
            "list",
            "把指定 proxy-providers 的所有节点作为组成员。",
            "引用不存在的提供商会报错；配合 filter/exclude-filter 使用。",
        ),
        _doc(
            "proxy-groups[].url",
            "测速 URL",
            "string",
            "url-test/fallback/load-balance 用于健康检查的 URL。",
            "建议使用返回 204 的稳定 URL；写错会让组不可用。",
        ),
        _doc(
            "proxy-groups[].interval",
            "测速间隔（秒）",
            "int",
            "自动测速组的检查间隔。",
            "越短越敏感但消耗更多；与调度器新鲜度联动。",
            default=300,
        ),
        _doc(
            "proxy-groups[].tolerance",
            "切换容差（ms）",
            "int",
            "自动测速组只有新节点延迟低于当前节点 tolerance 以上才切换，避免抖动。",
            "太小会频繁切换，太大不切换。",
            default=50,
        ),
        _doc(
            "proxy-groups[].lazy",
            "延迟测速（lazy）",
            "bool",
            "true 时未被使用的组不主动测速，减少资源消耗。",
            "可选；若开启，调度器可能看不到未使用组的新鲜延迟，要配合主动补测。",
            default=True,
            suggest=True,
        ),
        _doc(
            "proxy-groups[].timeout",
            "测速超时（ms）",
            "int",
            "自动测速单次超时时间。",
            "可选；太小会误判慢节点。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].max-failed-times",
            "最大失败次数",
            "int",
            "自动组连续失败多少次后判定不可用。",
            "可选。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].expected-status",
            "期望 HTTP 状态",
            "string",
            "健康检查期望的状态码（如 204）。",
            "可选。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].filter",
            "包含节点正则",
            "string",
            "仅包含名称匹配该正则的提供商节点。",
            "可选；写错可能导致组为空。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].exclude-filter",
            "排除节点正则",
            "string",
            "排除名称匹配该正则的提供商节点。",
            "可选；写错可能误排除节点。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].exclude-type",
            "排除节点类型",
            "string",
            "排除某类协议节点。",
            "可选。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].disable-udp",
            "禁用 UDP",
            "bool",
            "该组不转发 UDP。",
            "可选；开启可能影响游戏/QUIC。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].strategy",
            "负载均衡策略",
            "select",
            "load-balance 组的分配策略：round-robin / consistent-hashing / sticky-sessions。",
            "可选；仅 load-balance 类型有效。",
            options=["round-robin", "consistent-hashing", "sticky-sessions"],
            suggest=True,
        ),
        _doc(
            "proxy-groups[].hidden",
            "隐藏组",
            "bool",
            "是否在部分面板中隐藏该组。",
            "可选；不影响功能。",
            suggest=True,
        ),
        _doc(
            "proxy-groups[].icon",
            "组图标 URL",
            "string",
            "面板显示用的图标地址。",
            "可选；不影响功能。",
            suggest=True,
        ),
        _doc(
            "rule-providers",
            "规则集提供商",
            "object",
            "规则集来源定义；rules 中 RULE-SET 按名称引用这里。",
            "路径/URL 写错会导致对应规则集加载失败。",
        ),
        _doc(
            "rule-providers[].type",
            "规则集类型",
            "select",
            "file=本地文件；http=远程下载。",
            "改错会加载失败。",
            default="file",
            options=["file", "http"],
        ),
        _doc(
            "rule-providers[].behavior",
            "规则集行为",
            "select",
            "domain=域名规则；ipcidr=IP 段规则；classical=传统规则。",
            "必须与规则集内容一致，否则匹配失败。",
            default="domain",
            options=["domain", "ipcidr", "classical"],
        ),
        _doc(
            "rule-providers[].format",
            "规则集格式",
            "select",
            "mrs=二进制优化格式；text=文本规则；yaml=YAML 规则。",
            "必须与文件实际格式一致。",
            default="mrs",
            options=["mrs", "text", "yaml"],
        ),
        _doc(
            "rule-providers[].path",
            "规则集本地路径",
            "string",
            "本地文件相对配置目录的路径。",
            "写错会导致规则集缺失。",
        ),
        _doc(
            "rule-providers[].url",
            "规则集下载地址",
            "string",
            "http 类型规则集的下载 URL。",
            "写错会导致规则集更新失败。",
        ),
        _doc(
            "rule-providers[].interval",
            "规则集更新间隔（秒）",
            "int",
            "http 规则集自动更新间隔。",
            "可选；太频繁增加请求。",
        ),
        _doc(
            "rule-providers[].proxy",
            "规则集下载代理",
            "string",
            "下载规则集使用的代理出口。",
            "可选。",
        ),
        _doc(
            "listeners",
            "入站监听列表",
            "list",
            "除主代理端口外的额外入站（hy2/anytls/trojan/ss/http/socks 等），当前有 13 个。",
            "端口/证书/密码改错会导致对应入站不可用；改动通常需要重启内核。",
            reload="restart",
        ),
        _doc("listeners[].name", "监听名称", "string", "监听项唯一名称。", "改名不影响运行但影响维护识别。", reload="restart"),
        _doc("listeners[].type", "监听类型", "string", "http/socks/shadowsocks/trojan/hysteria2/anytls 等。", "修改需要重启，且协议参数要匹配。", reload="restart"),
        _doc("listeners[].port", "监听端口", "int", "监听端口（当前业务占用 300xx/99xx）。", "端口冲突会导致启动失败；修改需要重启。", reload="restart"),
        _doc("listeners[].listen", "监听地址", "string", "监听网卡地址；:: 表示所有 IPv6/IPv4。", "改错可能导致外部连不上。", reload="restart"),
        _doc("listeners[].users", "认证用户", "object", "用户名到密码的映射。", "敏感；不回显。修改需要重启。", reload="restart", sensitive=True),
        _doc("listeners[].certificate", "证书路径", "string", "TLS 证书文件路径。", "写错会导致 TLS 入站启动失败。", reload="restart"),
        _doc("listeners[].private-key", "私钥路径", "string", "TLS 私钥文件路径（敏感路径）。", "写错会导致启动失败。", reload="restart", sensitive=True),
        _doc("listeners[].alpn", "ALPN", "list", "TLS ALPN 列表（如 h3）。", "需与客户端一致。", reload="restart"),
        _doc("listeners[].udp", "启用 UDP", "bool", "该入站是否支持 UDP。", "按需。", reload="restart"),
        _doc("listeners[].cipher", "加密方式", "string", "shadowsocks 等入站加密方式。", "需与客户端一致。", reload="restart"),
        _doc("listeners[].ignore-client-bandwidth", "忽略客户端带宽", "bool", "hysteria2 入站是否忽略客户端带宽限制字段。", "按需。", reload="restart"),
        _doc(
            "rules",
            "路由规则列表",
            "list",
            "从上到下匹配，第一条命中生效；支持 RULE-SET、DOMAIN/IP-CIDR、AND/OR/NOT、MATCH 等。",
            "顺序写错会导致分流错误；目标必须存在。",
        ),
        _doc(
            "sub-rules",
            "子规则",
            "object",
            "把多条子规则组合成一个 SUB-RULE 引用。",
            "可选；复杂分流时用。",
        ),
        _doc(
            "experimental",
            "实验性配置",
            "object",
            "历史实验字段容器，1.19.x 多数已不需要。",
            "不建议使用旧字段，写错可能无效。",
            status="deprecated",
        ),
    )
    # mark docs for optional suggestion entries
    optional_paths = {
        "geodata-loader",
        "external-controller-cors",
        "external-doh-server",
        "geo-auto-update",
        "geo-update-interval",
        "etag-support",
        "disable-keep-alive",
        "interface-name",
        "routing-mark",
        "dns.direct-nameserver-follow-policy",
        "dns.nameserver-policy",
        "dns.proxy-server-nameserver-policy",
        "dns.fallback",
        "sniffer.skip-src-address",
        "sniffer.skip-dst-address",
        "proxy-groups[].lazy",
        "proxy-groups[].timeout",
        "proxy-groups[].max-failed-times",
        "proxy-groups[].expected-status",
        "proxy-groups[].filter",
        "proxy-groups[].exclude-filter",
        "proxy-groups[].exclude-type",
        "proxy-groups[].disable-udp",
        "proxy-groups[].strategy",
        "proxy-groups[].hidden",
        "proxy-groups[].icon",
        "proxy-providers[].filter",
        "proxy-providers[].exclude-filter",
        "proxy-providers[].exclude-type",
    }
    for p, d in docs.items():
        if p in optional_paths:
            d["suggest"] = True
    return docs


FIELD_DOCS = _build_docs()

SECTION_SPECS = [
    {
        "key": "general",
        "title": "全局与入站",
        "desc": "控制运行模式、监听端口、API、性能开关和 GEO 数据；监听端口类改动需要重启内核。",
        "keys": [
            "mode",
            "log-level",
            "ipv6",
            "port",
            "socks-port",
            "mixed-port",
            "redir-port",
            "tproxy-port",
            "allow-lan",
            "bind-address",
            "authentication",
            "skip-auth-prefixes",
            "external-controller",
            "external-controller-cors",
            "external-ui",
            "external-ui-name",
            "external-ui-url",
            "external-doh-server",
            "unified-delay",
            "tcp-concurrent",
            "find-process-mode",
            "keep-alive-interval",
            "keep-alive-idle",
            "disable-keep-alive",
            "geodata-loader",
            "geodata-mode",
            "geo-auto-update",
            "geo-update-interval",
            "geox-url",
            "etag-support",
            "profile",
            "interface-name",
            "routing-mark",
        ],
    },
    {
        "key": "dns",
        "title": "DNS",
        "desc": "mihomo DNS 与 FakeIP 设置；当前由 mosdns 接管解析链路，改错可能直接断网。",
        "keys": ["dns"],
    },
    {
        "key": "sniffer",
        "title": "嗅探",
        "desc": "从连接内容识别域名；当前关闭，启用会增加开销并可能改变分流结果。",
        "keys": ["sniffer"],
    },
    {
        "key": "providers",
        "title": "代理提供商",
        "desc": "机场/自建订阅源；URL 与凭据默认隐藏，修改前确认是否保留原值。",
        "keys": ["proxy-providers"],
    },
    {
        "key": "proxies",
        "title": "节点",
        "desc": "手动节点列表；当前主要是回家内网 direct 节点，修改会影响引用它的策略组。",
        "keys": ["proxies"],
    },
    {
        "key": "groups",
        "title": "策略组",
        "desc": "策略组与成员；组名、成员被规则、调度器、候选池和集合引用，改名/删除前必须看影响提示。",
        "keys": ["proxy-groups"],
    },
    {
        "key": "rules",
        "title": "规则与规则集",
        "desc": "规则集定义和路由规则；规则从上到下匹配，顺序决定分流结果。",
        "keys": ["rule-providers", "rules", "sub-rules"],
    },
    {
        "key": "listeners",
        "title": "Listeners 入站",
        "desc": "额外入站服务（当前 13 个）；端口、证书、认证改动通常需要重启内核。",
        "keys": ["listeners"],
    },
    {
        "key": "other",
        "title": "其它 / 扩展字段",
        "desc": "未归类的配置段和高级字段；未知字段也会保留，不会被丢弃。",
        "keys": [],
    },
]

# Keys whose value is a dict keyed by user-defined names; normalize to [] item docs
MAP_SECTIONS = {"proxy-providers": "proxy-providers[]", "rule-providers": "rule-providers[]"}
LIST_OBJECT_SECTIONS = {
    "proxies": "proxies[]",
    "proxy-groups": "proxy-groups[]",
    "listeners": "listeners[]",
}
ARRAY_TEMPLATES = {
    "proxy-providers": {
        "type": "http",
        "url": "",
        "path": "./proxy_providers/new.yaml",
        "interval": 3600,
        "proxy": "DIRECT",
        "health-check": {
            "enable": True,
            "url": "http://www.gstatic.com/generate_204",
            "interval": 300,
            "lazy": True,
        },
    },
    "proxies": {
        "name": "新节点",
        "type": "ss",
        "server": "example.com",
        "port": 443,
        "cipher": "aes-128-gcm",
        "password": "",
    },
    "proxy-groups": {"name": "新策略组", "type": "select", "proxies": ["DIRECT"]},
    "rule-providers": {
        "type": "file",
        "behavior": "domain",
        "format": "mrs",
        "path": "./rules/new.mrs",
    },
    "listeners": {
        "name": "new-listener",
        "type": "http",
        "port": 30000,
        "listen": "0.0.0.0",
    },
}
SECTION_DEFAULT_VALUES = {
    "dns": {},
    "sniffer": {},
    "proxy-providers": {},
    "proxies": [],
    "proxy-groups": [],
    "rule-providers": {},
    "listeners": [],
    "rules": [],
}


def _is_sensitive(path_parts, key):
    if any(str(p) in ("users",) for p in path_parts):
        return True
    k = str(key).lower()
    if k in SENSITIVE_KEYS:
        return True
    if k == "url" and path_parts and path_parts[0] == "proxy-providers":
        return True
    return False


def _mask_sensitive_value(v):
    if isinstance(v, dict):
        return {k: _mask_sensitive_value(vv) for k, vv in v.items()}
    if isinstance(v, list):
        return [_mask_sensitive_value(x) for x in v]
    if isinstance(v, str):
        return MASK
    return v


def _unmask_sensitive_value(candidate, base):
    if isinstance(candidate, dict):
        return {
            k: _unmask_sensitive_value(
                v, base.get(k) if isinstance(base, dict) else None
            )
            for k, v in candidate.items()
        }
    if isinstance(candidate, list):
        return [
            _unmask_sensitive_value(
                v,
                base[i] if isinstance(base, list) and i < len(base) else None,
            )
            for i, v in enumerate(candidate)
        ]
    if isinstance(candidate, str) and candidate == MASK and base is not None:
        return copy.deepcopy(base)
    return candidate


def mask_config(data, path=()):
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            if _is_sensitive(path, k):
                out[k] = _mask_sensitive_value(v)
            else:
                out[k] = mask_config(v, path + (k,))
        return out
    if isinstance(data, list):
        return [mask_config(v, path) for v in data]
    if isinstance(data, str) and any(str(p) in ("users",) for p in path):
        return MASK
    return data


def unmask_config(candidate, base, path=()):
    if isinstance(candidate, dict):
        out = {}
        for k, v in candidate.items():
            if (
                isinstance(base, dict)
                and k in base
                and _is_sensitive(path, k)
            ):
                out[k] = _unmask_sensitive_value(v, base[k])
            else:
                out[k] = unmask_config(
                    v, base.get(k) if isinstance(base, dict) else None, path + (k,)
                )
        return out
    if isinstance(candidate, list):
        base_list = base if isinstance(base, list) else []
        return [
            unmask_config(v, base_list[i] if i < len(base_list) else None, path)
            for i, v in enumerate(candidate)
        ]
    return candidate


class _ConfigLoader(yaml.SafeLoader):
    pass


_ConfigLoader.yaml_implicit_resolvers = {
    key: [
        (tag, regexp)
        for (tag, regexp) in vals
        if tag
        not in (
            "tag:yaml.org,2002:bool",
            "tag:yaml.org,2002:timestamp",
        )
    ]
    for key, vals in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_ConfigLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


class _ConfigDumper(yaml.SafeDumper):
    pass


_ConfigDumper.yaml_implicit_resolvers = {
    key: [
        (tag, regexp)
        for (tag, regexp) in vals
        if tag
        not in (
            "tag:yaml.org,2002:bool",
            "tag:yaml.org,2002:timestamp",
        )
    ]
    for key, vals in yaml.SafeDumper.yaml_implicit_resolvers.items()
}
_ConfigDumper.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


def safe_load_yaml(text):
    return yaml.load(text, Loader=_ConfigLoader)


def dump_yaml(data):
    return yaml.dump(
        data,
        Dumper=_ConfigDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=4096,
    )


def _md5_bytes(raw):
    return hashlib.md5(raw).hexdigest()


def _sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def _parse_args(argv):
    binary = None
    config_dir = None
    config_file = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if i == 0:
            binary = a
        if a == "-d" and i + 1 < len(argv):
            config_dir = argv[i + 1]
            i += 2
            continue
        if a.startswith("-d") and len(a) > 2:
            config_dir = a[2:]
        elif a == "-f" and i + 1 < len(argv):
            config_file = argv[i + 1]
            i += 2
            continue
        elif a.startswith("-f") and len(a) > 2:
            config_file = a[2:]
        i += 1
    return binary, config_dir, config_file


def detect_mihomo_process():
    pids = []
    try:
        with open("/var/run/mihomo.pid", "r", encoding="utf-8") as f:
            pid = int((f.read() or "").strip())
            if os.path.isdir("/proc/%d" % pid):
                pids.append(pid)
    except Exception:
        pass
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            if pid in pids:
                continue
            try:
                with open("/proc/%d/cmdline" % pid, "rb") as f:
                    raw = f.read()
            except Exception:
                continue
            if b"mihomo" in raw:
                pids.append(pid)
    except Exception:
        pass
    for pid in pids:
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                raw = f.read()
            argv = [x.decode("utf-8", "replace") for x in raw.split(b"\x00") if x]
            if not argv:
                continue
            if "mihomo" not in os.path.basename(argv[0]):
                continue
            binary, config_dir, config_file = _parse_args(argv)
            if not config_dir:
                try:
                    config_dir = os.readlink("/proc/%d/cwd" % pid)
                except Exception:
                    config_dir = "/cus/mihomo"
            config_dir = os.path.abspath(config_dir)
            if config_file:
                active = (
                    config_file
                    if os.path.isabs(config_file)
                    else os.path.join(config_dir, config_file)
                )
            else:
                active = os.path.join(config_dir, "config.yaml")
            exe = None
            try:
                exe = os.readlink("/proc/%d/exe" % pid)
            except Exception:
                exe = binary
            return {
                "pid": pid,
                "argv": argv,
                "binary": exe or binary or "/cus/bin/mihomo",
                "config_dir": config_dir,
                "config_file": os.path.abspath(active),
            }
        except Exception:
            continue
    return None


def _read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _classify_file(name, full, active):
    base = os.path.basename(full)
    low = base.lower()
    if os.path.abspath(full) == os.path.abspath(active):
        return "active"
    if "bak" in low or low.startswith("backup-config") or ".backup" in low:
        return "backup"
    if low in (
        "mihomo_official.yaml",
        "mihomo_official.yml",
        "mihomo_smart.yaml",
        "mihomo_smart.yml",
        "config-v2.yaml",
        "config-v2.yml",
    ) or "official" in low or "smart" in low:
        return "profile"
    return "other"


def _config_summary(data):
    if not isinstance(data, dict):
        return {}
    def _count(key):
        v = data.get(key)
        return len(v) if isinstance(v, (list, dict)) else 0
    return {
        "providers": _count("proxy-providers"),
        "proxies": _count("proxies"),
        "groups": _count("proxy-groups"),
        "rule_providers": _count("rule-providers"),
        "listeners": _count("listeners"),
        "rules": _count("rules"),
        "sections": len(data.keys()),
    }


def _script_refs(config_dir):
    path = os.path.join(config_dir, "engine-switch.sh")
    refs = {}
    if not os.path.exists(path):
        return refs
    try:
        text = _read_text(path)
    except Exception:
        return refs
    for m in re.finditer(r"([A-Za-z0-9_.\-]+\.ya?ml)", text):
        name = m.group(1)
        refs.setdefault(name, 0)
        refs[name] += 1
    return refs


def _walk_paths(data):
    paths = set()
    values = {}

    def visit(val, path):
        if isinstance(val, dict):
            for k, v in val.items():
                child = (path + "." + k) if path else k
                paths.add(child)
                values[child] = v
                if path == "" and k in MAP_SECTIONS:
                    item_base = MAP_SECTIONS[k]
                    paths.add(item_base)
                    if isinstance(v, dict):
                        for _name, item in v.items():
                            visit(item, item_base)
                elif path == "" and k in LIST_OBJECT_SECTIONS:
                    item_base = LIST_OBJECT_SECTIONS[k]
                    paths.add(item_base)
                    if isinstance(v, list):
                        for item in v:
                            visit(item, item_base)
                elif isinstance(v, dict) and not (path == "" and k in ("proxy-providers", "rule-providers")):
                    # nested objects like dns, sniffer, profile, health-check etc.
                    # avoid exploding provider/group inner objects into unknown docs
                    if child == "geox-url" or child in ("hosts",):
                        for sk, sv in v.items():
                            sp = child + "." + sk
                            paths.add(sp)
                            values[sp] = sv
                    else:
                        visit(v, child)
        elif isinstance(val, list):
            if val and all(isinstance(x, dict) for x in val) and not path.endswith("[]"):
                for item in val:
                    visit(item, path + "[]")
    visit(data, "")
    return paths, values


def _deep_get(data, dotted):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _flatten_strings(obj, out=None):
    if out is None:
        out = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                out.append(k)
            _flatten_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _flatten_strings(v, out)
    return out


def _mask_for_display(v):
    if isinstance(v, dict):
        out = {}
        for k, val in v.items():
            low = str(k).lower()
            if low in SENSITIVE_KEYS or low in ("url", "users", "authentication"):
                out[k] = MASK if isinstance(val, str) else _mask_sensitive_value(val)
            else:
                out[k] = _mask_for_display(val)
        return out
    if isinstance(v, list):
        return [_mask_for_display(x) for x in v]
    if isinstance(v, str) and v == MASK:
        return MASK
    return v


def _fmt_val(v, sensitive=False, deep=False):
    if sensitive:
        return "（已隐藏）"
    if isinstance(v, (dict, list)):
        try:
            s = json.dumps(_mask_for_display(v), ensure_ascii=False)
        except Exception:
            s = str(v)
        if len(s) > 240:
            s = s[:240] + "…"
        return ("已修改（已隐藏）" if deep else s)
    s = "" if v is None else str(v)
    if len(s) > 240:
        s = s[:240] + "…"
    return s


def diff_configs(old, new, path=()):
    changes = []

    def add_change(p, kind, before=None, after=None, sensitive=False):
        changes.append(
            {
                "path": ".".join(str(x) for x in p),
                "kind": kind,
                "before": _fmt_val(before, sensitive, True) if kind != "added" else None,
                "after": _fmt_val(after, sensitive, True) if kind != "removed" else None,
                "sensitive": sensitive,
            }
        )

    if isinstance(old, dict) and isinstance(new, dict):
        keys = list(old.keys())
        for k in new.keys():
            if k not in keys:
                keys.append(k)
        for k in keys:
            sens = _is_sensitive(path, k)
            if k not in old:
                add_change(path + (k,), "added", None, new[k], sens)
            elif k not in new:
                add_change(path + (k,), "removed", old[k], None, sens)
            elif old[k] != new[k]:
                if isinstance(old[k], (dict, list)) and isinstance(new[k], type(old[k])):
                    changes.extend(diff_configs(old[k], new[k], path + (k,)))
                else:
                    add_change(path + (k,), "changed", old[k], new[k], sens)
        return changes
    path_sensitive = any(
        str(p).lower() in SENSITIVE_KEYS or str(p) in ("users", "authentication")
        for p in path
    ) or ("proxy-providers" in path and "url" in path)
    if isinstance(old, list) and isinstance(new, list):
        if all(isinstance(x, dict) and "name" in x for x in old) and all(
            isinstance(x, dict) and "name" in x for x in new
        ):
            om = {x.get("name"): x for x in old}
            nm = {x.get("name"): x for x in new}
            for name in om:
                if name not in nm:
                    add_change(path + (name,), "removed", om[name], None, path_sensitive)
                elif om[name] != nm[name]:
                    changes.extend(diff_configs(om[name], nm[name], path + (name,)))
            for name in nm:
                if name not in om:
                    add_change(path + (name,), "added", None, nm[name], path_sensitive)
        elif all(not isinstance(x, (dict, list)) for x in old) and all(
            not isinstance(x, (dict, list)) for x in new
        ):
            # preserve order diff for scalar list (rules, filters, etc.)
            sm = difflib.SequenceMatcher(a=[str(x) for x in old], b=[str(x) for x in new])
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == "equal":
                    continue
                if tag in ("delete", "replace"):
                    for idx in range(i1, i2):
                        add_change(
                            path + ("#%d" % idx,),
                            "removed",
                            old[idx],
                            None,
                            path_sensitive,
                        )
                if tag in ("insert", "replace"):
                    for idx in range(j1, j2):
                        add_change(
                            path + ("#%d" % idx,),
                            "added",
                            None,
                            new[idx],
                            path_sensitive,
                        )
        else:
            if old != new:
                add_change(path, "changed", old, new, path_sensitive)
        return changes
    if old != new:
        add_change(path, "changed", old, new, path_sensitive)
    return changes


def _split_rule_fields(rule):
    parts = []
    buf = []
    depth = 0
    for ch in rule:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return [p for p in parts if p != ""]


class ConfigCenter:
    def __init__(self, engine):
        self.engine = engine
        self.root = os.path.join(engine.data_dir, "config_center")
        self.profiles_dir = os.path.join(self.root, "profiles")
        self.backups_dir = os.path.join(self.root, "backups")
        self.tmp_dir = os.path.join(self.root, "tmp")
        self.workdrafts_dir = os.path.join(self.root, "workdrafts")
        self.lock = threading.RLock()
        for d in (
            self.root,
            self.profiles_dir,
            self.backups_dir,
            self.tmp_dir,
            self.workdrafts_dir,
        ):
            os.makedirs(d, exist_ok=True)
        self._file_cache = {}

    # ---------------- discovery ----------------
    def kernel_info(self):
        info = {
            "ok": False,
            "version": "",
            "raw": "",
        }
        try:
            data = self.engine.client._request("GET", "/version", timeout=5)
            if isinstance(data, dict):
                info["ok"] = True
                info["version"] = data.get("version") or ""
                info["meta"] = bool(data.get("meta"))
                info["raw"] = data.get("version") or ""
        except Exception as exc:
            info["error"] = str(exc)
        return info

    def _default_config_path(self):
        m = self.engine.cfg.data.get("mihomo") or {}
        return os.path.abspath(m.get("config_path") or "/cus/mihomo/config.yaml")

    def discover(self):
        proc = detect_mihomo_process()
        default_path = self._default_config_path()
        if proc:
            config_dir = proc["config_dir"]
            active = proc["config_file"]
        else:
            active = default_path
            config_dir = os.path.dirname(active)
        config_dir = os.path.abspath(config_dir or os.path.dirname(active))
        active = os.path.abspath(active)
        refs = _script_refs(config_dir)
        candidates = []
        try:
            names = os.listdir(config_dir)
        except Exception:
            names = []
        extra = [active, default_path]
        for name in names:
            full = os.path.join(config_dir, name)
            if not os.path.isfile(full):
                continue
            if not name.lower().endswith((".yaml", ".yml")):
                continue
            candidates.append(full)
        for p in extra:
            if p and os.path.isfile(p) and os.path.abspath(p) not in [
                os.path.abspath(x) for x in candidates
            ]:
                candidates.append(p)
        files = []
        active_hash = None
        for full in sorted(candidates, key=lambda x: os.path.basename(x).lower()):
            info = self.file_info(full, active, refs)
            if info.get("is_active"):
                active_hash = info.get("md5")
            files.append(info)
        for info in files:
            if active_hash and info.get("md5") == active_hash and not info.get("is_active"):
                info["same_as_active"] = True
        kernel = self.kernel_info()
        return {
            "ts": int(time.time()),
            "process": proc,
            "config_dir": config_dir,
            "active_path": active,
            "kernel": kernel,
            "files": files,
            "script_refs": refs,
            "managed_files": {
                "official": os.path.join(config_dir, "mihomo_official.yaml"),
                "smart": os.path.join(config_dir, "mihomo_smart.yaml"),
                "backup": os.path.join(config_dir, "backup-config.yaml"),
                "legacy_v2": os.path.join(config_dir, "config-v2.yaml"),
                "switch_script": os.path.join(config_dir, "engine-switch.sh"),
            },
        }

    def file_info(self, full, active=None, refs=None):
        full = os.path.abspath(full)
        if active is None:
            proc = detect_mihomo_process()
            if proc:
                active = proc["config_file"]
            else:
                active = self._default_config_path()
        if refs is None:
            refs = _script_refs(os.path.dirname(full))
        base = os.path.basename(full)
        st = os.stat(full)
        with open(full, "rb") as f:
            raw = f.read()
        md5 = _md5_bytes(raw)
        sha = _sha256_bytes(raw)
        summary = {}
        valid = True
        error = ""
        try:
            data = safe_load_yaml(raw.decode("utf-8", "replace"))
            if not isinstance(data, dict):
                valid = False
                error = "顶层不是 YAML 对象"
            else:
                summary = _config_summary(data)
        except Exception as exc:
            valid = False
            error = str(exc)
        kind = _classify_file(base, full, active)
        return {
            "path": full,
            "name": base,
            "kind": kind,
            "is_active": os.path.abspath(full) == os.path.abspath(active),
            "same_as_active": False,
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "md5": md5,
            "sha256": sha,
            "valid": valid,
            "error": error,
            "summary": summary,
            "script_refs": refs.get(base, 0),
            "managed_by_script": refs.get(base, 0) > 0,
        }

    def read_file(self, path):
        allowed = self._allowed_paths()
        path = os.path.abspath(path)
        if path not in allowed:
            raise ValueError("不允许访问该路径")
        raw = _read_text(path)
        data = safe_load_yaml(raw)
        if not isinstance(data, dict):
            raise ValueError("配置文件顶层不是对象")
        return {
            "path": path,
            "data": mask_config(data),
            "hash": hashlib.md5(raw.encode("utf-8")).hexdigest(),
        }

    def _allowed_paths(self):
        disc = self.discover()
        paths = {os.path.abspath(f["path"]) for f in disc["files"]}
        paths.add(os.path.abspath(disc["active_path"]))
        return paths

    # ---------------- profiles / versions ----------------
    def _profile_dir(self, profile_id):
        if not re.match(r"^[A-Za-z0-9_-]+$", profile_id or ""):
            raise ValueError("无效的方案 ID")
        return os.path.join(self.profiles_dir, profile_id)

    def _load_meta(self, profile_id):
        p = os.path.join(self._profile_dir(profile_id), "meta.json")
        if not os.path.exists(p):
            raise ValueError("方案不存在")
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)

    def _save_meta(self, profile_id, meta):
        p = os.path.join(self._profile_dir(profile_id), "meta.json")
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)

    def _version_paths(self, profile_id, version):
        d = os.path.join(self._profile_dir(profile_id), "versions")
        os.makedirs(d, exist_ok=True)
        return (
            os.path.join(d, "v%d.json" % version),
            os.path.join(d, "v%d.yaml" % version),
        )

    def _write_version(self, profile_id, version, data, note, source_path, source_hash, base_target_hash):
        jp, yp = self._version_paths(profile_id, version)
        raw = dump_yaml(data)
        tmp = jp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, jp)
        tmpy = yp + ".tmp"
        with open(tmpy, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmpy, yp)
        return {
            "version": version,
            "label": "v%d" % version,
            "ts": int(time.time()),
            "note": note or "",
            "source_path": source_path,
            "source_hash": source_hash,
            "base_target_hash": base_target_hash,
            "data_md5": _md5_bytes(raw.encode("utf-8")),
            "size": len(raw.encode("utf-8")),
        }

    def _new_profile_id(self, name):
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name or "config").strip("-")[:24] or "config"
        return "p-%s-%s-%s" % (
            slug,
            time.strftime("%Y%m%d-%H%M%S"),
            uuid.uuid4().hex[:6],
        )

    def create_profile(self, name, data=None, source_path="", source_hash="", note=""):
        with self.lock:
            if data is None:
                data = {
                    "mode": "rule",
                    "log-level": "warning",
                    "unified-delay": True,
                    "tcp-concurrent": True,
                    "find-process-mode": "off",
                    "proxy-groups": [],
                    "rules": ["MATCH,DIRECT"],
                    "rule-providers": {},
                    "proxy-providers": {},
                    "proxies": [],
                }
            pid = self._new_profile_id(name)
            os.makedirs(self._profile_dir(pid), exist_ok=True)
            version_meta = self._write_version(
                pid,
                1,
                data,
                note or "新建方案",
                source_path,
                source_hash,
                source_hash,
            )
            meta = {
                "id": pid,
                "name": name or "新配置方案",
                "created_at": int(time.time()),
                "updated_at": int(time.time()),
                "source_path": source_path,
                "source_hash": source_hash,
                "last_synced_hash": source_hash,
                "edited": False,
                "applied_versions": [],
                "versions": [version_meta],
            }
            self._save_meta(pid, meta)
            return self._public_meta(meta)

    def import_file(self, path, name=None):
        path = os.path.abspath(path)
        allowed = self._allowed_paths()
        if path not in allowed:
            raise ValueError("不允许导入该路径")
        raw = _read_text(path)
        data = safe_load_yaml(raw)
        if not isinstance(data, dict):
            raise ValueError("配置文件顶层不是对象")
        md5 = hashlib.md5(raw.encode("utf-8")).hexdigest()
        with self.lock:
            prof = self.create_profile(
                name or ("%s 草稿" % os.path.basename(path)),
                data=copy.deepcopy(data),
                source_path=path,
                source_hash=md5,
                note="从 %s 导入" % path,
            )
            return prof

    def list_profiles(self):
        profiles = []
        if not os.path.isdir(self.profiles_dir):
            return profiles
        for name in sorted(os.listdir(self.profiles_dir)):
            d = os.path.join(self.profiles_dir, name)
            if not os.path.isdir(d):
                continue
            try:
                meta = self._load_meta(name)
                profiles.append(self._public_meta(meta))
            except Exception:
                continue
        profiles.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
        return profiles

    def _workdraft_path(self, profile_id):
        return os.path.join(self.workdrafts_dir, "%s.json" % profile_id)

    def save_workdraft(self, profile_id, version, data):
        if not isinstance(data, dict):
            raise ValueError("临时草稿数据必须是对象")
        self._load_meta(profile_id)  # ensure profile exists
        payload = {
            "profile_id": profile_id,
            "version": int(version) if version is not None else None,
            "ts": int(time.time()),
            "data": mask_config(data),
        }
        path = self._workdraft_path(profile_id)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, path)
        return {"ok": True, "ts": payload["ts"]}

    def get_workdraft(self, profile_id, version=None):
        path = self._workdraft_path(profile_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            return None
        if version is not None and payload.get("version") is not None:
            if int(payload.get("version")) != int(version):
                return None
        return payload

    def discard_workdraft(self, profile_id):
        path = self._workdraft_path(profile_id)
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception as exc:
            self.engine._record_subsystem_error("configcenter_discard_workdraft", exc)
        return {"ok": True}

    def delete_profile(self, profile_id):
        d = self._profile_dir(profile_id)
        if not os.path.isdir(d):
            raise ValueError("方案不存在")
        shutil.rmtree(d)
        self.discard_workdraft(profile_id)
        return {"ok": True, "id": profile_id}

    def cleanup_unedited(self):
        removed = []
        if not os.path.isdir(self.profiles_dir):
            return {"ok": True, "removed": removed, "count": 0}
        for name in sorted(os.listdir(self.profiles_dir)):
            d = os.path.join(self.profiles_dir, name)
            if not os.path.isdir(d):
                continue
            try:
                meta = self._load_meta(name)
            except Exception:
                continue
            has_draft = os.path.exists(self._workdraft_path(name))
            if (
                not meta.get("edited")
                and not meta.get("applied_versions")
                and not has_draft
            ):
                try:
                    shutil.rmtree(d)
                    removed.append(meta.get("name") or name)
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter_cleanup_unedited", exc)
        return {"ok": True, "removed": removed, "count": len(removed)}

    def _public_meta(self, meta):
        out = copy.deepcopy(meta)
        out["latest_version"] = (
            out["versions"][-1]["version"] if out.get("versions") else None
        )
        has_draft = os.path.exists(self._workdraft_path(meta.get("id", "")))
        out["has_workdraft"] = has_draft
        out["unedited"] = (
            not meta.get("edited")
            and not meta.get("applied_versions")
            and not has_draft
        )
        return out

    def _load_version_raw(self, profile_id, version=None):
        meta = self._load_meta(profile_id)
        if not meta.get("versions"):
            raise ValueError("方案没有版本")
        if version is None:
            vmeta = meta["versions"][-1]
        else:
            vmeta = next(
                (v for v in meta["versions"] if int(v["version"]) == int(version)),
                None,
            )
            if not vmeta:
                raise ValueError("版本不存在")
        jp, _yp = self._version_paths(profile_id, vmeta["version"])
        with open(jp, "r", encoding="utf-8") as f:
            data = json.load(f)
        return meta, vmeta, data

    def get_version(self, profile_id, version=None, masked=True):
        meta, vmeta, data = self._load_version_raw(profile_id, version)
        return {
            "profile": self._public_meta(meta),
            "version": vmeta,
            "data": mask_config(data) if masked else data,
            "workdraft": self.get_workdraft(profile_id, vmeta.get("version")),
        }

    def save_version(self, profile_id, data, note=""):
        if not isinstance(data, dict):
            raise ValueError("配置数据必须是对象")
        with self.lock:
            meta, latest, latest_data = self._load_version_raw(profile_id)
            merged = unmask_config(copy.deepcopy(data), latest_data)
            # ensure JSON-serializable
            json.dumps(merged, ensure_ascii=False)
            next_v = max(int(v["version"]) for v in meta["versions"]) + 1
            base_hash = meta.get("last_synced_hash") or meta.get("source_hash") or ""
            vmeta = self._write_version(
                profile_id,
                next_v,
                merged,
                note or "保存草稿",
                meta.get("source_path") or "",
                meta.get("source_hash") or "",
                base_hash,
            )
            meta["versions"].append(vmeta)
            meta["updated_at"] = int(time.time())
            meta["edited"] = True
            self._save_meta(profile_id, meta)
            self.discard_workdraft(profile_id)
            return {
                "profile": self._public_meta(meta),
                "version": vmeta,
                "data": mask_config(merged),
            }

    def restore_version(self, profile_id, version, note=""):
        with self.lock:
            meta, _vmeta, data = self._load_version_raw(profile_id, version)
            return self.save_version(
                profile_id,
                mask_config(data),
                note or ("恢复自 v%s" % version),
            )

    def diff_profile(self, profile_id, version=None, against="active", against_version=None):
        _meta, vmeta, raw = self._load_version_raw(profile_id, version)
        if against == "version" and against_version is not None:
            _m2, _v2, other = self._load_version_raw(profile_id, against_version)
            label = "v%s" % against_version
        elif against == "file" and vmeta.get("source_path"):
            path = vmeta["source_path"]
            other = safe_load_yaml(_read_text(path))
            label = path
        else:
            disc = self.discover()
            other = safe_load_yaml(_read_text(disc["active_path"]))
            label = disc["active_path"]
        return {
            "against": against,
            "against_label": label,
            "changes": diff_configs(
                other if isinstance(other, dict) else {},
                raw,
            ),
        }

    # ---------------- audit / validation ----------------
    def audit_data(self, data, kernel_version=""):
        present, _values = _walk_paths(data if isinstance(data, dict) else {})
        removed = []
        deprecated = []
        for path in sorted(present):
            doc = FIELD_DOCS.get(path)
            if not doc:
                continue
            if doc.get("status") == "removed":
                removed.append(
                    {
                        "path": path,
                        "label": doc.get("label"),
                        "replacement": (
                            REMOVED_FIELDS.get(path) or {}
                        ).get("replacement", ""),
                        "removed_in": (
                            REMOVED_FIELDS.get(path) or {}
                        ).get("removed_in", doc.get("since")),
                    }
                )
            elif doc.get("status") == "deprecated":
                deprecated.append(
                    {
                        "path": path,
                        "label": doc.get("label"),
                        "note": DEPRECATED_FIELDS.get(path, "旧字段，建议不用"),
                    }
                )
        available = []
        for path, doc in FIELD_DOCS.items():
            if not doc.get("suggest"):
                continue
            if "[]" in path:
                # only suggest if parent section exists or configured
                parent = path.split("[")[0]
                if parent not in present:
                    continue
                continue
            if path in present:
                continue
            available.append(
                {
                    "path": path,
                    "label": doc.get("label"),
                    "type": doc.get("type"),
                    "default": doc.get("default"),
                    "desc": doc.get("desc"),
                    "effect": doc.get("effect"),
                    "reload": doc.get("reload"),
                    "status": doc.get("status"),
                    "why": "1.19.33 支持且当前配置未显式设置（可选，不必须）",
                }
            )
        top_unknown = []
        if isinstance(data, dict):
            known_top = {p.split(".")[0].split("[")[0] for p in FIELD_DOCS}
            for k in data.keys():
                if k not in known_top:
                    top_unknown.append(k)
        return {
            "kernel_version": kernel_version,
            "present_count": len(present),
            "available": available,
            "removed_present": removed,
            "deprecated_present": deprecated,
            "unknown_top": top_unknown,
        }

    def validate_data(
        self,
        data,
        base_data=None,
        target_path=None,
        run_kernel=True,
        profile_id=None,
        version=None,
    ):
        errors = []
        warnings = []
        if not isinstance(data, dict):
            return {
                "ok": False,
                "errors": ["配置顶层必须是对象"],
                "warnings": [],
                "kernel_test": {"skipped": True, "ok": False},
                "restart_required": [],
                "audit": {},
            }
        data = copy.deepcopy(data)
        if base_data is not None:
            data = unmask_config(data, base_data)
        disc = self.discover()
        active_path = disc["active_path"]
        kernel_version = (disc.get("kernel") or {}).get("version") or ""
        audit = self.audit_data(data, kernel_version)
        for item in audit.get("removed_present") or []:
            errors.append(
                "%s 已在当前内核移除：%s；请删除或迁移（%s）"
                % (
                    item.get("path"),
                    item.get("label"),
                    item.get("replacement") or "见字段说明",
                )
            )
        for item in audit.get("deprecated_present") or []:
            warnings.append(
                "%s 是旧写法（%s），建议改用新结构"
                % (item.get("path"), item.get("note"))
            )
        for key in audit.get("unknown_top") or []:
            warnings.append("顶级字段 %s 未在字段说明库中，保留但请确认拼写" % key)

        # duplicate / reference checks
        providers = data.get("proxy-providers") if isinstance(data.get("proxy-providers"), dict) else {}
        proxies = data.get("proxies") if isinstance(data.get("proxies"), list) else []
        groups = data.get("proxy-groups") if isinstance(data.get("proxy-groups"), list) else []
        rule_providers = data.get("rule-providers") if isinstance(data.get("rule-providers"), dict) else {}
        listeners = data.get("listeners") if isinstance(data.get("listeners"), list) else []
        rules = data.get("rules") if isinstance(data.get("rules"), list) else []
        proxy_names = set(providers.keys())
        for p in proxies:
            if isinstance(p, dict) and p.get("name"):
                if p["name"] in proxy_names:
                    errors.append("节点名称重复：%s" % p["name"])
                proxy_names.add(p["name"])
        group_names = set()
        for g in groups:
            if not isinstance(g, dict):
                errors.append("proxy-groups 条目必须是对象")
                continue
            name = g.get("name")
            if not name:
                errors.append("策略组缺少 name")
                continue
            if name in group_names or name in proxy_names:
                errors.append("策略组名称重复：%s" % name)
            group_names.add(name)
        for g in groups:
            if not isinstance(g, dict):
                continue
            gname = g.get("name")
            for member in g.get("proxies") or []:
                if (
                    member not in BUILTIN_TARGETS
                    and member not in group_names
                    and member not in proxy_names
                ):
                    warnings.append(
                        "策略组 %s 的成员 %s 不在当前配置节点/策略组/提供商缓存中（若是提供商动态节点可忽略）"
                        % (gname, member)
                    )
            for use in g.get("use") or []:
                if use not in providers:
                    errors.append("策略组 %s 引用了不存在的提供商：%s" % (gname, use))
        for rule in rules:
            if not isinstance(rule, str):
                errors.append("rules 条目必须是字符串")
                continue
            parts = _split_rule_fields(rule)
            if not parts:
                continue
            rtype = parts[0].upper()
            if rtype == "RULE-SET" and len(parts) >= 2:
                if parts[1] not in rule_providers:
                    errors.append("规则 %s 引用了不存在的规则集：%s" % (rule[:80], parts[1]))
            if rtype == "SUB-RULE" and len(parts) >= 2:
                sub_rules = data.get("sub-rules") or {}
                if parts[1] not in sub_rules:
                    errors.append("规则 %s 引用了不存在的子规则：%s" % (rule[:80], parts[1]))
            if rtype in ("MATCH",):
                target = parts[1] if len(parts) > 1 else ""
            elif len(parts) >= 3:
                target = parts[2]
            else:
                target = ""
            if target and (
                target not in BUILTIN_TARGETS
                and target not in group_names
                and target not in proxy_names
            ):
                warnings.append(
                    "规则 %s 的目标 %s 不在当前策略组/节点/内置策略中" % (rule[:80], target)
                )
        # listeners / port validation
        seen_ports = {}
        for key in ("port", "socks-port", "mixed-port", "redir-port", "tproxy-port"):
            val = data.get(key)
            if val is None:
                continue
            try:
                ival = int(val)
            except Exception:
                errors.append("%s 必须是数字" % key)
                continue
            if ival < 0 or ival > 65535:
                errors.append("%s 端口超出范围：%s" % (key, val))
            if ival > 0:
                if ival in seen_ports:
                    errors.append("端口重复：%s 与 %s 都是 %s" % (key, seen_ports[ival], ival))
                seen_ports[ival] = key
        lnames = set()
        for item in listeners:
            if not isinstance(item, dict):
                errors.append("listeners 条目必须是对象")
                continue
            lname = item.get("name")
            if lname in lnames:
                errors.append("listener 名称重复：%s" % lname)
            lnames.add(lname)
            try:
                port = int(item.get("port"))
            except Exception:
                errors.append("listener %s 端口无效" % lname)
                continue
            if port < 1 or port > 65535:
                errors.append("listener %s 端口超出范围" % lname)
            if port in seen_ports:
                warnings.append(
                    "listener %s 端口 %s 与 %s 重复" % (lname, port, seen_ports[port])
                )
            seen_ports[port] = "listener:%s" % lname
        # scheduler impact check
        sched_impact = self._scheduler_impact(data, disc, base_data=base_data)
        for imp in sched_impact:
            if imp.get("severity") == "error":
                errors.append(imp["text"])
            else:
                warnings.append(imp["text"])

        restart_required = []
        active_data = None
        try:
            active_data = safe_load_yaml(_read_text(active_path))
        except Exception:
            active_data = None
        if isinstance(active_data, dict):
            for key in sorted(RESTART_KEYS):
                if active_data.get(key) != data.get(key):
                    restart_required.append(
                        {
                            "key": key,
                            "label": RESTART_LABELS.get(key, key),
                            "reason": "该字段改动需要重启 mihomo 才能完整生效",
                        }
                    )

        kernel_test = {"skipped": True, "ok": False, "output": ""}
        if run_kernel:
            kernel_test = self._kernel_test(data, disc)

        return {
            "ok": not errors and (kernel_test.get("skipped") or kernel_test.get("ok")),
            "errors": errors,
            "warnings": warnings,
            "kernel_test": kernel_test,
            "restart_required": restart_required,
            "audit": audit,
            "scheduler_impact": sched_impact,
            "target_path": target_path,
            "active_path": active_path,
            "kernel_version": kernel_version,
        }

    def _scheduler_impact(self, data, disc, base_data=None):
        impacts = []
        try:
            sched = self.engine.cfg.data
        except Exception:
            return impacts
        active_path = disc["active_path"]
        try:
            old = safe_load_yaml(_read_text(active_path))
        except Exception:
            old = {}
        if base_data is not None and isinstance(base_data, dict):
            old = base_data
        if not isinstance(old, dict):
            old = {}
        def section_names(cfg, key):
            v = cfg.get(key)
            if isinstance(v, dict):
                return set(v.keys())
            if isinstance(v, list):
                return {x.get("name") for x in v if isinstance(x, dict) and x.get("name")}
            return set()
        old_groups = section_names(old, "proxy-groups")
        new_groups = section_names(data, "proxy-groups")
        old_provs = set((old.get("proxy-providers") or {}).keys()) if isinstance(old.get("proxy-providers"), dict) else set()
        new_provs = set((data.get("proxy-providers") or {}).keys()) if isinstance(data.get("proxy-providers"), dict) else set()
        # collect scheduler config strings
        strings = _flatten_strings(sched)
        joined = "\n".join(strings)
        for name in sorted(old_groups - new_groups):
            if re.search(r"(^|[^A-Za-z0-9_])" + re.escape(name) + r"($|[^A-Za-z0-9_])", joined):
                impacts.append(
                    {
                        "severity": "error",
                        "type": "removed_group",
                        "name": name,
                        "text": "策略组 %s 被删除或改名，但智能调度配置（规则/候选池/集合/流量额度）仍引用它；请先在智能调度里迁移或改名，否则相关规则会失效。" % name,
                    }
                )
        for name in sorted(old_provs - new_provs):
            if re.search(r"(^|[^A-Za-z0-9_])" + re.escape(name) + r"($|[^A-Za-z0-9_])", joined):
                impacts.append(
                    {
                        "severity": "warning",
                        "type": "removed_provider",
                        "name": name,
                        "text": "代理提供商 %s 被删除或改名，但智能调度/CF/负载惩罚/集合可能仍引用它，请检查。" % name,
                    }
                )
        return impacts

    def _kernel_test(self, data, disc):
        binary = (disc.get("process") or {}).get("binary") or "/cus/bin/mihomo"
        config_dir = disc["config_dir"]
        if not os.path.exists(binary):
            return {
                "skipped": True,
                "ok": False,
                "output": "未找到内核二进制 %s，跳过内核级测试" % binary,
            }
        os.makedirs(self.tmp_dir, exist_ok=True)
        tmp_path = os.path.join(
            self.tmp_dir, "test-%d-%d.yaml" % (os.getpid(), int(time.time() * 1000))
        )
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(dump_yaml(data))
            proc = subprocess.run(
                [binary, "-t", "-d", config_dir, "-f", tmp_path],
                capture_output=True,
                text=True,
                timeout=45,
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            ok = proc.returncode == 0 and "test is successful" in out
            # Surface explicit removed/error messages even when exit 0
            hard_err = [
                line
                for line in out.splitlines()
                if "level=fatal" in line or "level=error" in line or "unmarshal" in line
            ]
            if hard_err and any("is removed" in x or "unmarshal" in x for x in hard_err):
                ok = False
            lines = out.splitlines()
            if len(lines) > 30:
                out = "\n".join(lines[:10] + ["…"] + lines[-20:])
            return {"skipped": False, "ok": bool(ok), "output": out[-3000:]}
        except subprocess.TimeoutExpired:
            return {"skipped": False, "ok": False, "output": "mihomo -t 校验超时（45 秒）"}
        except Exception as exc:
            return {"skipped": False, "ok": False, "output": "内核校验执行失败：%s" % exc}
        finally:
            try:
                os.remove(tmp_path)
            except Exception as exc:
                self.engine._record_subsystem_error("configcenter__kernel_test", exc)

    # ---------------- apply / rollback / restart ----------------
    def apply(
        self,
        profile_id,
        version=None,
        target_path=None,
        force=False,
        restart=False,
        note="",
    ):
        with self.lock:
            meta, vmeta, data = self._load_version_raw(profile_id, version)
            disc = self.discover()
            active_path = disc["active_path"]
            config_dir = disc["config_dir"]
            target = os.path.abspath(target_path or meta.get("source_path") or active_path)
            allowed = {os.path.abspath(f["path"]) for f in disc["files"]}
            allowed.add(os.path.abspath(active_path))
            if target not in allowed and os.path.dirname(target) != config_dir:
                return {"ok": False, "status": "forbidden", "message": "目标文件不在配置目录中"}
            if not target.lower().endswith((".yaml", ".yml")):
                return {"ok": False, "status": "forbidden", "message": "目标必须是 yaml 文件"}
            is_active = os.path.abspath(target) == os.path.abspath(active_path)
            current_target_data = None
            if os.path.exists(target):
                try:
                    current_target_data = safe_load_yaml(_read_text(target))
                except Exception:
                    current_target_data = None
            validation = self.validate_data(
                data,
                base_data=current_target_data if isinstance(current_target_data, dict) else None,
                target_path=target,
                run_kernel=True,
                profile_id=profile_id,
                version=vmeta.get("version"),
            )
            if not validation.get("ok"):
                return {
                    "ok": False,
                    "status": "invalid",
                    "message": "校验未通过，未修改任何文件",
                    "validation": validation,
                }
            if is_active and validation.get("restart_required") and not restart:
                return {
                    "ok": False,
                    "status": "restart_required",
                    "message": "本次修改包含必须重启 mihomo 才能生效的字段，已禁止自动应用。请确认后点击“重启并应用”。",
                    "restart_required": validation.get("restart_required"),
                    "validation": validation,
                }
            # conflict check if target hash changed since draft based
            current_hash = ""
            if os.path.exists(target):
                with open(target, "rb") as f:
                    current_hash = hashlib.md5(f.read()).hexdigest()
            candidate_yaml = dump_yaml(data)
            candidate_hash = hashlib.md5(candidate_yaml.encode("utf-8")).hexdigest()
            base_hash = vmeta.get("base_target_hash") or ""
            source_path = meta.get("source_path") or ""
            if (
                not force
                and os.path.exists(target)
                and os.path.abspath(target) == os.path.abspath(source_path)
                and base_hash
                and current_hash not in (base_hash, candidate_hash)
            ):
                return {
                    "ok": False,
                    "status": "conflict",
                    "message": "目标文件在你编辑后已被其他方式修改（哈希不一致）。请先对比差异，确认覆盖请带 force 重试。",
                    "current_hash": current_hash,
                    "base_hash": base_hash,
                    "candidate_hash": candidate_hash,
                }
            # backup target
            ts = time.strftime("%Y%m%d-%H%M%S")
            backup_path = None
            if os.path.exists(target):
                backup_path = os.path.join(
                    self.backups_dir, "%s.%s.bak" % (os.path.basename(target), ts)
                )
                shutil.copy2(target, backup_path)
            # write atomically
            tmp_target = target + ".tmp-%d" % os.getpid()
            try:
                with open(tmp_target, "w", encoding="utf-8") as f:
                    f.write(candidate_yaml)
                if os.path.exists(target):
                    try:
                        shutil.copymode(target, tmp_target)
                    except Exception as exc:
                        self.engine._record_subsystem_error("configcenter_apply", exc)
                os.replace(tmp_target, target)
            except Exception as exc:
                try:
                    os.remove(tmp_target)
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter_apply", exc)
                return {
                    "ok": False,
                    "status": "write_failed",
                    "message": "写入目标文件失败：%s（未改动）" % exc,
                }
            result = {
                "ok": True,
                "status": "saved_file",
                "target_path": target,
                "is_active": is_active,
                "backup_path": backup_path,
                "applied_version": "v%s" % vmeta.get("version"),
                "message": "",
            }
            if is_active:
                if restart:
                    result.update(self._restart_and_check(target, backup_path))
                else:
                    reload_res = self._hot_reload(target, backup_path)
                    result.update(reload_res)
            # update profile sync hash on success
            if result.get("ok"):
                meta["last_synced_hash"] = candidate_hash
                meta["updated_at"] = int(time.time())
                meta.setdefault("applied_versions", []).append(
                    {
                        "version": "v%s" % vmeta.get("version"),
                        "ts": int(time.time()),
                        "target": target,
                        "status": result.get("status"),
                        "note": note,
                    }
                )
                self._save_meta(profile_id, meta)
                try:
                    self.engine.score_cache = {}
                    self.engine.diag_cache = None
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter_apply", exc)
            return result

    def _reload_request(self, target):
        try:
            self.engine.client._request(
                "PUT",
                "/configs?force=true",
                {"path": target},
                timeout=20,
            )
        except Exception:
            # Some versions accept an empty body and reload the current config path.
            self.engine.client._request(
                "PUT", "/configs?force=true", {}, timeout=20
            )

    def _hot_reload(self, target, backup_path):
        try:
            self._reload_request(target)
        except Exception as exc:
            restored = self._restore_backup(target, backup_path)
            if restored:
                try:
                    self._reload_request(target)
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter__hot_reload", exc)
            return {
                "ok": False,
                "status": "reload_failed",
                "message": "热重载失败：%s；%s"
                % (exc, "已自动回滚原配置" if restored else "自动回滚失败，请人工检查"),
                "rolled_back": restored,
            }
        time.sleep(1.5)
        healthy, detail = self._verify_mihomo()
        if not healthy:
            restored = self._restore_backup(target, backup_path)
            if restored:
                try:
                    self.engine.client._request(
                        "PUT", "/configs?force=true", {"path": target}, timeout=20
                    )
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter__hot_reload", exc)
            return {
                "ok": False,
                "status": "reload_unhealthy",
                "message": "热重载后内核健康检查失败：%s；%s"
                % (detail, "已自动回滚原配置" if restored else "自动回滚失败，请人工检查"),
                "rolled_back": restored,
            }
        return {
            "ok": True,
            "status": "reloaded",
            "message": "已热重载生效，内核健康检查通过",
            "detail": detail,
        }

    def _restore_backup(self, target, backup_path):
        if not backup_path or not os.path.exists(backup_path):
            return False
        try:
            shutil.copy2(backup_path, target)
            return True
        except Exception:
            return False

    def _verify_mihomo(self):
        for _ in range(5):
            try:
                data = self.engine.client._request("GET", "/version", timeout=5)
                if isinstance(data, dict) and data.get("version"):
                    return True, "version=%s" % data.get("version")
            except Exception as exc:
                self.engine._record_subsystem_error("configcenter__verify_mihomo", exc)
            time.sleep(1)
        return False, "mihomo API /version 无法连接"

    def _restart_and_check(self, target, backup_path):
        script = "/etc/init.d/mihomo"
        if not os.path.exists(script):
            return {
                "ok": False,
                "status": "restart_unavailable",
                "message": "未找到 /etc/init.d/mihomo，无法执行重启",
                "rolled_back": False,
            }
        try:
            proc = subprocess.run(
                [script, "restart"],
                capture_output=True,
                text=True,
                timeout=90,
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        except Exception as exc:
            restored = self._restore_backup(target, backup_path)
            return {
                "ok": False,
                "status": "restart_failed",
                "message": "执行重启失败：%s；%s"
                % (exc, "已回滚配置文件" if restored else "回滚失败"),
                "rolled_back": restored,
            }
        time.sleep(3)
        healthy, detail = self._verify_mihomo()
        if not healthy:
            restored = self._restore_backup(target, backup_path)
            if restored:
                try:
                    subprocess.run([script, "restart"], capture_output=True, text=True, timeout=90)
                except Exception as exc:
                    self.engine._record_subsystem_error("configcenter__restart_and_check", exc)
            return {
                "ok": False,
                "status": "restart_unhealthy",
                "message": "重启后内核健康检查失败：%s；%s（重启输出：%s）"
                % (detail, "已回滚并重新启动旧配置" if restored else "回滚失败，请人工检查", out[-500:]),
                "rolled_back": restored,
            }
        return {
            "ok": True,
            "status": "restarted",
            "message": "已重启 mihomo 并生效，健康检查通过",
            "detail": detail,
            "restart_output": out[-1000:],
        }

    def export_yaml(self, profile_id, version=None, include_secrets=False):
        _meta, _vmeta, data = self._load_version_raw(profile_id, version)
        if not include_secrets:
            data = mask_config(data)
        return dump_yaml(data)


def _build_doc_audit(data, kernel_version):
    # legacy helper kept for file_info compatibility
    try:
        paths, _ = _walk_paths(data)
        return {"present_count": len(paths)}
    except Exception:
        return {}
