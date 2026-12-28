"""A filter value nothing can be compared with is refused (422), not passed on to fail in a query."""
from tests.test_web_api import WebBase

S = "/api/servers/test1"


class FilterValueTests(WebBase):
    async def refused(self, path, **query):
        response = await self.web.get(path, **query)
        self.assertEqual(response.status, 422, (path, query, response.text))

    async def test_a_number_filter_takes_a_finite_number(self):
        for key in ("min_value", "max_value"):
            for value in ("nan", "inf", "-inf", "1e400"):
                with self.subTest(key=key, value=value):
                    await self.refused(f"{S}/entity-types/player/leaderboard", stat="kills", **{key: value})
                    await self.refused(f"{S}/entity-types/player/entities", stat="kills", **{key: value})
        for path in ("leaderboard", "entities"):
            response = await self.web.get(f"{S}/entity-types/player/{path}", stat="kills", min_value="-1.5", max_value="1e9")
            self.assertEqual(response.status, 200, response.text)

    async def test_a_date_whose_offset_leaves_the_calendar(self):
        for path, key in ((f"{S}/activity-log", "since"), (f"{S}/periods", "until"), (f"{S}/players", "seen_since"),
                          (f"{S}/entity-types/player/leaderboard", "created_before")):
            for value in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-12:00"):
                with self.subTest(path=path, value=value):
                    await self.refused(path, **{key: value})
        response = await self.web.get(f"{S}/activity-log", since="2026-01-31T00:00:00+02:00")
        self.assertEqual(response.status, 200, response.text)
