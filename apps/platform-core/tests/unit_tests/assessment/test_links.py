from time import perf_counter

import pytest

from platform_core.assessment.domain.links import has_link


@pytest.mark.parametrize(
    "text",
    [
        "Read https://foreign.test/indexes first.",
        "Подробнее: HTTP://foreign.test",
        "Open http://localhost:8080 and look.",
        "See www.foreign.test for more.",
        "Read [the guide](foreign/guide) again.",
        "Повторите тему ([документация](/docs)).",
        "The guide is at docs.python.org/3/library/asyncio.html.",
        "Прочитайте статьи на habr.com.",
        "Try leetcode.com, it helps.",
        "Откройте сайт документация.рф сегодня.",
        "Learn it at react.dev/learn or socket.io/docs.",
        "Fetch https://example.com/guide.",
        "Read redis.io/docs or KUBERNETES.IO/docs/concepts.",
        "Short links such as bit.ly/abc and t.me/channel.",
        "Train on leetcode.cn and follow roadmap.sh.",
        "Start at go.dev/tour/.",
        "See docs.rs/tokio for details.",
        "Look up pkg.go.dev/net/http#Client.",
        "Read DOCS.RS:443/serde/latest.",
        "Search docs.rs?query=tokio.",
        "Try ｇｏ．ｄｅｖ/\u200btour/.",
        "Read go。dev/ref/spec.",
        "Read [the docs](redis.io) again.",
        "Read [the docs](<example.com>) again.",
        "Read [the guide](foreign.dev?topic=lists).",
        "Visit //foreign.dev/start.",
        "See https://[::1]:8080/start.",
        "Read example.com.org today.",
        "Study joins at refactoring.guru/design-patterns.",
        "Read dev.to/someone/post.",
        "Practise at neetcode.io/practice.",
        "Read foreign.co/x.",
        "Read foreign.xyz/login.",
        "Read foreign.co.uk/x.",
        "Read foreign.com.br/x.",
        "Read notexample.com and my-example.com.",
        "Read example.com.foreign.org today.",
        "Read https:\u200b//foreign.test now, or ｈｔｔｐｓ://foreign.test.",
    ],
)
def test_addresses_are_links(text: str) -> None:
    assert has_link(text)


@pytest.mark.parametrize(
    "text",
    [
        "You know Node.js, Next.js, Vue.js and ASP.NET/C# well.",
        "Compare Socket.IO with WebSocket, and System.IO with java.io.",
        "Write to logger.info, call os.path.join() and read config.dev.",
        "Keep main.py, README.md, deploy.sh and docker-compose.yaml apart.",
        "Use src/main.rs, lib.rs, config.dev/local and std::io.",
        "Compare cargo.dev/test, my-docs.rs/test and mydocs.rs/test.",
        "Check go.dev.tools, docs.rs_parser and docs.rs2.",
        "Use tools.neetcode.io.client, roadmap.sh.old and my-dev.to/local.",
        "Read docs.rs and edit src/docs.rs.",
        "The package com.acme.org.tools and the class org.springframework.web.",
        "Handlers[name](request) and items[0](value) call a function.",
        "Use handlers[name](obj.attr) or items[0](a/b).",
        "Compute count // size or x//obj.value.",
        "Explain what the browser does with https:// and what with http://.",
        "A cookie of example.com is not sent to api.example.org.",
        "The address user@example.com passes this check.",
        "Разберите CI/CD, TCP/IP и Python 3.12.Затем повторите индексы.",
        "An array [1, 2, 3] (three items) takes O(n).",
        "The labels app.kubernetes.io/name, kubernetes.io/hostname and cert-manager.io/issuer.",
        "Use logger.info/debug or console.info/warn, and compare asp.net/core with others.",
        "Compare Node.js/Express with Next.js/React, and look at src/main.rs/mod.",
        "A lambda [&](int y) or [this](int a) keeps a reference.",
    ],
)
def test_technical_terms_are_no_links(text: str) -> None:
    assert not has_link(text)


@pytest.mark.parametrize("part", ["a.", "a-", "-", "[", "[a]", "example.", "x.io/", "docs.rs."])
def test_long_text_takes_little_time(part: str) -> None:
    started = perf_counter()
    assert not has_link(part * 20_000)
    assert perf_counter() - started < 2
