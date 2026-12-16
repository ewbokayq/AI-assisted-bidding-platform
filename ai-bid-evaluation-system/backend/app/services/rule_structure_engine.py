import re
from decimal import Decimal, InvalidOperation


class RuleStructureEngine:
    _INTERVAL_PATTERN = re.compile(
        r"(?P<name>[优良中差甲乙丙丁ABCD一二三四五六七八九十]{1,4})"
        r"(?:档|级|项|：|:)?(?:[^0-9]{0,8})"
        r"(?P<a>\d+(?:\.\d+)?)\s*[-~至到]\s*(?P<b>\d+(?:\.\d+)?)\s*分"
    )
    _FIXED_PATTERN = re.compile(
        r"(?P<name>[优良中差甲乙丙丁ABCD一二三四五六七八九十]{1,4})"
        r"(?:档|级|项|：|:)?(?:[^0-9]{0,8})"
        r"(?:得|计|赋|为)\s*(?P<score>\d+(?:\.\d+)?)\s*分"
    )
    _DEDUCTION_PATTERN = re.compile(r"(每|每项|每次|每处).{0,20}扣\s*(\d+(?:\.\d+)?)\s*分")

    def parse(self, rule_text: str | None, max_score) -> dict:
        text = (rule_text or "").strip()
        max_score_decimal = self._to_decimal(max_score)

        if not text:
            return {
                "score_mode": "unknown",
                "levels": [],
                "max_score": float(max_score_decimal),
                "notes": "规则文本为空",
            }

        interval_levels = self._parse_interval_levels(text)
        if len(interval_levels) >= 2:
            return {
                "score_mode": "interval",
                "levels": interval_levels,
                "max_score": float(max_score_decimal),
            }

        fixed_levels = self._parse_fixed_levels(text)
        if fixed_levels:
            return {
                "score_mode": "fixed_levels",
                "levels": fixed_levels,
                "max_score": float(max_score_decimal),
            }

        deduction = self._parse_deduction(text)
        if deduction is not None:
            return {
                "score_mode": "deduction",
                "levels": [],
                "max_score": float(max_score_decimal),
                "deduction_per_unit": float(deduction),
            }

        return {
            "score_mode": "text_rule",
            "levels": [],
            "max_score": float(max_score_decimal),
            "raw_rule": text,
        }

    def _parse_interval_levels(self, text: str) -> list[dict]:
        levels = []
        for match in self._INTERVAL_PATTERN.finditer(text):
            a = self._to_decimal(match.group("a"))
            b = self._to_decimal(match.group("b"))
            low = min(a, b)
            high = max(a, b)
            levels.append(
                {
                    "name": match.group("name"),
                    "min": float(low),
                    "max": float(high),
                }
            )
        return levels

    def _parse_fixed_levels(self, text: str) -> list[dict]:
        levels = []
        for match in self._FIXED_PATTERN.finditer(text):
            score = self._to_decimal(match.group("score"))
            levels.append(
                {
                    "name": match.group("name"),
                    "score": float(score),
                }
            )
        return levels

    def _parse_deduction(self, text: str) -> Decimal | None:
        match = self._DEDUCTION_PATTERN.search(text)
        if not match:
            return None
        return self._to_decimal(match.group(2))

    def _to_decimal(self, value) -> Decimal:
        try:
            return Decimal(str(value or 0))
        except (InvalidOperation, ValueError):
            return Decimal("0")


rule_structure_engine = RuleStructureEngine()
