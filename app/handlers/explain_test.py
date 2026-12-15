from __future__ import annotations

from app.handlers.registry import register
from app.handlers.test_info import TestInfo


@register
class ExplainTest(TestInfo):
    """"What does HDL mean?": same as test_info (value card by code + grounded explanation)."""
    name = "explain_test"
    cues = ("kya hota hai", "kya hai ye test", "matlab", "meaning", "what is", "what does", "what are",
            "kya karta hai", "kis liye", "kisliye", "kyun karte", "why is this test", "explain", "samjhao",
            "samjha do", "means", "क्या होता है", "मतलब", "किस लिए")
    priority = 45
    task = "Explain simply what the test measures and what the patient's value means. Do not repeat the numbers."
