import sys
import traceback


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication

        from src.ui.main_window import MainWindow
    except ImportError as exc:
        print(
            "Album 12x36 Studio requires Windows dependencies. "
            "On Windows run: pip install -r requirements.txt\n"
            f"Import error: {exc}",
            file=sys.stderr,
        )
        return 1

    try:
        app = QApplication(sys.argv)
        window = MainWindow()
        window.show()
        return app.exec()
    except Exception:
        print("Album 12x36 Studio failed to start:", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
