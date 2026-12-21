"""Tests for statement card detection — synthetic header text only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.parser import detect_card_from_text


def test_hdfc_swiggy_original_branding():
    text = "Your Swiggy HDFC Bank Credit Card Statement"
    assert detect_card_from_text(text) == "HDFC Swiggy"


def test_hdfc_swiggy_blck_variant_branding():
    # BLCK variant statements brand the card differently in the header;
    # they must still map to the same card label for continuity.
    for text in (
        "Your Swiggy BLCK HDFC Bank Credit Card Statement",
        "Swiggy BLCK Credit Card Statement",
        "BLCK HDFC Bank Credit Card Statement",
    ):
        assert detect_card_from_text(text) == "HDFC Swiggy"


def test_hdfc_diners_black_not_confused_with_blck():
    text = "Your HDFC Bank Diners Black Credit Card Statement"
    assert detect_card_from_text(text) == "HDFC Diners Black"


def test_unrecognized_text():
    assert detect_card_from_text("Some unrelated document") == ""
    assert detect_card_from_text("") == ""
