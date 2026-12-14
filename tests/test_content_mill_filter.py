"""Content-mill filler must not reach the script.

Positives are real titles from the 2026-08-29 evening episodes, where each was
narrated as news and padded to length because it had no reportable fact.
"""
import pytest
from pipeline.scriptwriter import _is_content_mill


@pytest.mark.parametrize("title", [
    "Pressure Relief Vent Membranes Market Expected to Surge Through 2035",
    "Global Battery Storage Market Size to Reach $50B by 2030",
    "SPX Gestao de Recursos Ltda Buys New Stake in Spotify Technology SA",
    "Vanguard Group Boosts Holdings in Nvidia Corp",
    "How to build a fall capsule wardrobe for kids that lasts all school year",
    "Holiday gift guide: the best deals we love",
])
def test_filters_content_mill(title):
    assert _is_content_mill(title)


@pytest.mark.parametrize("title", [
    "Nvidia's revenue forecast is so huge that Wall Street wonders if SpaceX is the reason",
    "Microsoft stock notches longest winning streak of the year",
    "Mark Walter's insurer Delaware Life sees two banks pause sale of its products amid probes",
    "Goodyear CEO says turnaround plan is on track",
    "Sony Music and Warner Chappell sue Anthropic over AI training",
    # A real acquisition is news; a holdings-disclosure notice is not.
    "AMD buys chip startup that hardwires AI models into its silicon",
])
def test_keeps_real_business_news(title):
    assert not _is_content_mill(title)
