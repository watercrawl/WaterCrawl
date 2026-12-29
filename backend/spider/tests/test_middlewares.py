"""Tests for spider downloader middlewares."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from scrapy import Request
from scrapy.exceptions import IgnoreRequest

from spider.middlewares import LimitRequestsMiddleware, PlaywrightMiddleware


class TestLimitRequestsMiddleware:
    def _make_request(self, url):
        r = MagicMock()
        r.url = url
        return r

    def test_spider_opened_resets_counter(self):
        mw = LimitRequestsMiddleware(max_requests=3)
        mw.dispatched = 99
        mw.spider_opened(MagicMock())
        assert mw.dispatched == 0

    def test_process_request_counts_requests(self):
        mw = LimitRequestsMiddleware(max_requests=3)
        mw.spider_opened(MagicMock())
        for _ in range(3):
            mw.process_request(self._make_request("https://example.com/"), None)
        assert mw.dispatched == 3

    def test_robots_txt_does_not_count(self):
        mw = LimitRequestsMiddleware(max_requests=1)
        mw.spider_opened(MagicMock())
        mw.process_request(self._make_request("https://example.com/robots.txt"), None)
        mw.process_request(self._make_request("https://example.com/robot.txt"), None)
        assert mw.dispatched == 0

    def test_raises_ignore_request_at_limit(self):
        mw = LimitRequestsMiddleware(max_requests=1)
        mw.spider_opened(MagicMock())
        mw.process_request(self._make_request("https://example.com/a"), None)
        with pytest.raises(IgnoreRequest):
            mw.process_request(self._make_request("https://example.com/b"), None)

    def test_process_response_passthrough(self):
        mw = LimitRequestsMiddleware(max_requests=1)
        resp = MagicMock()
        assert mw.process_response(MagicMock(), resp, MagicMock()) is resp

    def test_process_exception_returns_none(self):
        mw = LimitRequestsMiddleware(max_requests=1)
        assert mw.process_exception(MagicMock(), Exception(), MagicMock()) is None


class TestPlaywrightMiddleware:
    URL = "https://example.com/"

    def _process(self, mocker, payload):
        mocker.patch(
            "spider.middlewares.httpx.AsyncClient.post",
            new=AsyncMock(
                return_value=httpx.Response(
                    200,
                    json=payload,
                    request=httpx.Request("POST", "http://playwright/html"),
                )
            ),
        )
        self.pubsub = MagicMock()
        mw = PlaywrightMiddleware(
            helpers=MagicMock(timeout=15000),
            pubsub_service=self.pubsub,
            playwright_server="http://playwright",
        )
        return mw.process_request(Request(self.URL), MagicMock())

    async def test_success_returns_rendered_response(self, mocker):
        response = await self._process(
            mocker, {"status_code": 200, "html": "<p>hi</p>"}
        )
        assert response.status == 200
        assert response.text == "<p>hi</p>"
        self.pubsub.send_feed.assert_not_called()

    @pytest.mark.parametrize(
        "error, expected",
        [
            ({"error": "Forbidden"}, "Forbidden"),
            ({"error": None}, "Unknown error"),
            ({}, "Unknown error"),
        ],
    )
    async def test_target_error_status_ignores_request(self, mocker, error, expected):
        """Regression: ``raise None`` surfaced as a TypeError in the feed (#228)."""
        with pytest.raises(IgnoreRequest, match=rf"status 403\): {expected}"):
            await self._process(mocker, {"status_code": 403, "html": "", **error})

        self.pubsub.send_feed.assert_called_once()
        assert self.pubsub.send_feed.call_args.kwargs["feed_type"] == "error"
        assert expected in self.pubsub.send_feed.call_args.args[0]
