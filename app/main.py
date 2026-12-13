import logging
import multiprocessing

from dotenv import load_dotenv

from app.bot import Bot
from app.config import Config


def main():
    load_dotenv()
    try:
        config = Config.from_env()
    except ValueError as exc:
        raise SystemExit(f"Configuration error: {exc}") from None
    logging.basicConfig(level=config.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("discord.gateway").setLevel(logging.WARNING)
    Bot(config).run(config.token, log_handler=None)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
