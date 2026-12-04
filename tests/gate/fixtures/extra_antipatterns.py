# Anti-patrones adicionales que el código del Reto 1 no incluye literalmente.
import logging
import time
from time import sleep as pause

API_PASSWORD = "Sup3rS3cret!"


def test_sleeps():
    time.sleep(2)
    pause(1)


def test_login(client):
    client.login(username="qa", password="Bank1234!")


def test_swallowed_with_logging(resp):
    try:
        assert resp.ok
    except AssertionError:
        logging.warning("ignorado")


def test_empty_except(resp):
    try:
        resp.json()
    except ValueError:
        pass
