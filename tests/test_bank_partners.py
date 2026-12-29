"""
SBI, HDFC and ESAF (29 Dec 2026): each bank's copy rules, poster sign and photo prompt.
SBI's stay as they were; HDFC's and ESAF's name their own bank.
"""
import pytest
from pydantic import ValidationError

from src.services import bank_partners, creative_brief, image_prompts, partner_copy, poster_renderer


def test_sbi_is_the_default_and_keeps_its_brief():
    assert partner_copy.current().key == "sbi"
    sbi = partner_copy.get(None)
    assert sbi.facts is creative_brief.FACTS and sbi.angles is creative_brief.ANGLES and sbi.knowledge is None
    assert bank_partners.normalise("HDFC") == "hdfc" and bank_partners.normalise("other") == "sbi"


def test_the_context_picks_the_bank():
    with bank_partners.using("esaf"):
        assert partner_copy.current().key == "esaf"
        with bank_partners.using("hdfc"):
            assert partner_copy.current().key == "hdfc"
        assert partner_copy.current().key == "esaf"
    assert partner_copy.current().key == "sbi"


def test_hdfc_copy_carries_no_money_or_education_and_defaults_to_hindi():
    hdfc = partner_copy.get("hdfc")
    assert hdfc.default_language == "hi"
    assert hdfc.problems("निवेश ₹3 लाख") and hdfc.problems("12th pass")
    assert not hdfc.problems("HDFC बैंक कस्टमर सर्विस पॉइंट खोलें, Eko के साथ")


def test_esaf_copy_never_says_zero_investment_and_allows_only_its_fees():
    esaf = partner_copy.get("esaf")
    assert esaf.problems("zero investment") and esaf.problems("₹5 lakh")
    assert not esaf.problems("Registration ₹2,100, Micro ATM ₹1,300 + GST optional. Koi bada investment nahi.")
    assert not any("commission" in f.lower() and "₹" in f for f in esaf.facts)


def test_the_poster_sign_and_photo_name_the_bank():
    style = next(iter(image_prompts.STYLES))
    sbi_prompt = image_prompts.build(style, "A scene.", "Punjab")
    with bank_partners.using("esaf"):
        assert "#283F8C" in poster_renderer.band_open() and "data:image" in poster_renderer.band_mark()
        assert "data:image" in poster_renderer.badge_mark() and "SBI" not in poster_renderer.badge_mark()
        esaf_prompt = image_prompts.build(style, "A scene.", "Punjab")
    with bank_partners.using("hdfc"):
        assert "#004C8F" in poster_renderer.band_open()
    assert poster_renderer.band_open() == '<div class="band">'
    assert "ESAF" in esaf_prompt and "State Bank" not in esaf_prompt
    assert "ESAF" not in sbi_prompt


def test_the_generate_request_takes_only_the_three_banks():
    from src.routers.template_studio import GenerateRequest
    assert GenerateRequest(state="Punjab").partner == "sbi"
    assert GenerateRequest(state="Punjab", partner="esaf").partner == "esaf"
    with pytest.raises(ValidationError):
        GenerateRequest(state="Punjab", partner="axis")


def test_a_generation_names_its_bank():
    class T:
        generation = {"partner": "hdfc"}
    assert bank_partners.of_template(T()) == "hdfc"
    assert bank_partners.of_generation(None) == "sbi"
