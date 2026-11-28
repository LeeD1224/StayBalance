"""允许 ``python -m staybalance`` 启动 CLI。"""

from staybalance.adapters.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
