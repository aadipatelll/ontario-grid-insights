import pytest
import requests
import responses

from pipeline.download import DownloadError, ReportNotFoundError, download_report

URL = "https://reports-public.ieso.ca/public/Demand/PUB_Demand.csv"


def _no_sleep(_: float) -> None:
    return None


@responses.activate
def test_download_returns_body() -> None:
    responses.get(URL, body=b"data")
    assert download_report(URL, sleep=_no_sleep) == b"data"


@responses.activate
def test_download_retries_transient_errors_then_succeeds() -> None:
    responses.get(URL, status=503)
    responses.get(URL, body=requests.ConnectionError("reset"))
    responses.get(URL, body=b"ok")
    delays: list[float] = []
    assert download_report(URL, max_attempts=3, backoff_s=1, sleep=delays.append) == b"ok"
    assert delays == [1, 2]  # exponential backoff


@responses.activate
def test_download_gives_up_after_max_attempts() -> None:
    responses.get(URL, status=500)
    with pytest.raises(DownloadError, match="after 2 attempts"):
        download_report(URL, max_attempts=2, sleep=_no_sleep)
    assert len(responses.calls) == 2


@responses.activate
def test_download_404_is_not_retried() -> None:
    responses.get(URL, status=404)
    with pytest.raises(ReportNotFoundError):
        download_report(URL, max_attempts=3, sleep=_no_sleep)
    assert len(responses.calls) == 1


@responses.activate
def test_download_client_error_is_not_retried() -> None:
    responses.get(URL, status=403)
    with pytest.raises(DownloadError, match="403"):
        download_report(URL, max_attempts=3, sleep=_no_sleep)
    assert len(responses.calls) == 1
