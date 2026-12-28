import argparse
import sys
import webbrowser

from . import db, models, mover
from .scan import Scanner
from .server import App, serve


def load_models() -> models.Models | None:
    try:
        models.download()
    except Exception as error:
        print(f"Модели не скачались: {error}")
        return None
    print("Проверяю модели...", flush=True)
    return models.Models() if models.runtime_works() else None


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="photo-cleaner")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--require-models", action="store_true", help="fail without the models")
    args = parser.parse_args()

    loaded = load_models()
    if not loaded:
        if args.require_models:
            sys.exit("Модели не работают")
        print("Работаю без моделей: найду только файлы с названием или размером скриншота.")

    db.init()
    con = db.connect()
    mover.recover(con)
    con.close()

    try:
        server = serve(App(Scanner(loaded)), args.port)
    except OSError:
        sys.exit(f"Порт {args.port} занят. Возможно, программа уже запущена.")
    url = f"http://127.0.0.1:{args.port}/"
    print(f"\nОткрой {url}\nЧтобы закончить, закрой это окно.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
