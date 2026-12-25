"""Проверки Playwright на локальной имитации страницы Shorts, без реального аккаунта."""

import tempfile
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
from youtube import screen, perform

# Упрощённая разметка ленты, включая скрытые комментарии и соседний ролик.
HTML = """<!doctype html><meta charset=utf-8>
<div id="navigation-button-down"><button onclick="this.dataset.clicked='yes'">Next</button></div>
<div id="navigation-button-up"><button onclick="this.dataset.clicked='yes'">Previous</button></div>
<ytd-reel-video-renderer is-active>
  <like-button-view-model><button aria-label="Like this video" aria-pressed="false"
    onclick="this.setAttribute('aria-pressed','true')">Like</button></like-button-view-model>
  <button aria-label="Dislike this video">Dislike</button>
  <button aria-label="Comments 13" onclick="document.querySelector('#panel').style.display='block'">Comments</button>
</ytd-reel-video-renderer>
<ytd-reel-video-renderer><button aria-label="Like this video" onclick="throw Error('wrong item')">other</button></ytd-reel-video-renderer>
<ytd-engagement-panel-section-list-renderer id="panel" target-id="engagement-panel-comments-section" style="display:none">
  <button aria-label="Close comments" onclick="this.parentElement.style.display='none'">Close</button>
  <div id="list" style="width:200px;height:120px;overflow:auto"><div style="height:2000px">Comments</div></div>
</ytd-engagement-panel-section-list-renderer>
"""


class DomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel="msedge", headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        # Подменяем сетевой ответ тестовой разметкой, чтобы не обращаться к YouTube.
        self.page.route(
            "https://www.youtube.com/**",
            lambda route: route.fulfill(body=HTML, content_type="text/html"),
        )
        self.page.goto("https://www.youtube.com/shorts/demo")
        self.page.bring_to_front()

    def tearDown(self):
        self.page.close()

    def test_feed_and_navigation(self):
        self.assertEqual(screen(self.page), "feed")
        self.assertTrue(perform(self.page, "next"))
        self.assertEqual(
            self.page.locator("#navigation-button-down button").get_attribute("data-clicked"),
            "yes",
        )
        self.assertTrue(perform(self.page, "previous"))

    def test_only_active_like_no_unlike(self):
        self.assertTrue(perform(self.page, "like"))
        self.assertEqual(
            self.page.locator(
                "ytd-reel-video-renderer[is-active] like-button-view-model button"
            ).get_attribute("aria-pressed"),
            "true",
        )
        self.assertFalse(perform(self.page, "like"))

    def test_open_scroll_close_comments(self):
        self.assertTrue(perform(self.page, "open_comments"))
        self.assertEqual(screen(self.page), "comments")
        self.assertFalse(perform(self.page, "like"))
        self.assertTrue(perform(self.page, "scroll", 70))
        self.assertEqual(self.page.locator("#list").evaluate("(e) => e.scrollTop"), 70)
        self.assertTrue(perform(self.page, "scroll", -40))
        self.assertEqual(self.page.locator("#list").evaluate("(e) => e.scrollTop"), 30)
        self.assertTrue(perform(self.page, "close_comments"))
        self.assertEqual(screen(self.page), "feed")

    def test_other_page_and_ambiguous_active_safe(self):
        self.page.goto("https://www.youtube.com/watch?v=demo")
        self.assertEqual(screen(self.page), "other")
        self.assertFalse(perform(self.page, "next"))
        self.page.goto("https://www.youtube.com/shorts/demo")
        self.page.locator("ytd-reel-video-renderer").last.evaluate(
            "e => e.setAttribute('is-active','')"
        )
        self.assertEqual(screen(self.page), "other")
        self.assertFalse(perform(self.page, "like"))

    def test_text_focus_blocks_actions(self):
        self.page.evaluate(
            "document.body.insertAdjacentHTML('beforeend','<input id=search>'); document.querySelector('#search').focus()"
        )
        self.assertEqual(screen(self.page), "other")
        self.assertFalse(perform(self.page, "next"))

    def test_persistent_profile_keeps_local_session(self):
        with tempfile.TemporaryDirectory() as profile:
            # Первый запуск сохраняет тестовое значение, второй проверяет тот же профиль.
            for value in ("remember", "verify"):
                context = self.playwright.chromium.launch_persistent_context(
                    profile, channel="msedge", headless=True
                )
                try:
                    page = context.pages[0]
                    page.route(
                        "https://www.youtube.com/**",
                        lambda route: route.fulfill(body=HTML, content_type="text/html"),
                    )
                    page.goto("https://www.youtube.com/shorts/demo")
                    if value == "remember":
                        page.evaluate("localStorage.setItem('test-session', 'saved')")
                    else:
                        self.assertEqual(
                            page.evaluate("localStorage.getItem('test-session')"), "saved"
                        )
                finally:
                    context.close()

    def test_unmarked_centered_reel(self):
        self.page.locator("ytd-reel-video-renderer[is-active]").evaluate(
            "e => {e.removeAttribute('is-active'); e.style.display='block'; e.style.height='700px'}"
        )
        self.assertEqual(screen(self.page), "feed")
        self.assertTrue(perform(self.page, "next"))

    def test_russian_like_label(self):
        self.page.locator("like-button-view-model button").evaluate(
            """e => {e.setAttribute('aria-label', 'поставить отметку "Нравится"'); e.parentElement.replaceWith(e)}"""
        )
        self.assertTrue(perform(self.page, "like"))
