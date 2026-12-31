"""支持 ``python -m magic_world``（需要 src 在 sys.path 或已安装包）。"""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())

