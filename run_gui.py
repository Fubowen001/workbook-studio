try:
    from src.qt_app import main
except ModuleNotFoundError as exc:
    if exc.name != "PySide6":
        raise
    raise SystemExit(
        "缺少 PySide6，请先运行：python -m pip install -r requirements.txt"
    ) from exc

if __name__ == "__main__":
    main()
