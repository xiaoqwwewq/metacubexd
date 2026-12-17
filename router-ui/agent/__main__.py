import argparse
import os
import signal
import sys
import threading
import time

from .config import Config
from .engine import Engine
from .web import make_server


def main():
    parser = argparse.ArgumentParser(description="MetaCubeXD router-side scheduler")
    parser.add_argument(
        "--config",
        default=os.environ.get("ROUTER_UI_CONFIG", "/opt/router-ui/config.json"),
    )
    parser.add_argument("--once", action="store_true", help="run one tick and exit")
    args = parser.parse_args()

    if not os.path.exists(args.config):
        Config(args.config).save()
    engine = Engine(args.config)
    if args.once:
        engine.tick()
        import json

        print(json.dumps(engine.status(), ensure_ascii=False, indent=2))
        return

    engine.start()
    static_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static"
    )
    router = engine.cfg.data.get("router") or {}
    httpd = make_server(
        engine,
        static_dir,
        listen=router.get("listen", "0.0.0.0"),
        port=router.get("port", 51890),
    )

    def _stop(*_):
        engine.stop()
        # shutdown() blocks until serve_forever returns, so it cannot run in
        # the signal handler thread (the one currently inside serve_forever).
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print("router-ui listening on %s:%s" % (router.get("listen"), router.get("port")))
    try:
        httpd.serve_forever()
    finally:
        engine.stop()


if __name__ == "__main__":
    main()
    time.sleep(0.1)
    sys.exit(0)
