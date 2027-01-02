"""Regression tests for generic peer-to-peer / P2P technology signals (#377)."""

from caselinker.processing.pattern.pattern_processing import extract_technology_signals


def test_generic_peer_to_peer_network_is_stored() -> None:
    out = extract_technology_signals({"case_text": "He used a peer-to-peer network."})
    assert out.get("p2p_clients") == ["peer-to-peer"]


def test_peer_to_peer_without_hyphens_and_p2p_acronym() -> None:
    for text in (
        "Files were shared over a peer to peer file sharing network.",
        "Investigators downloaded images via P2P.",
    ):
        out = extract_technology_signals({"case_text": text})
        assert out.get("p2p_clients") == ["peer-to-peer"], text


def test_named_client_and_generic_peer_to_peer_both_stored() -> None:
    out = extract_technology_signals(
        {"case_text": "He used LimeWire, a peer-to-peer program."}
    )
    assert out.get("p2p_clients") == ["LimeWire", "peer-to-peer"]


def test_p2p_payment_phrases_are_excluded() -> None:
    for text in (
        "P2P payment app",
        "He paid using a P2P payment app.",
        "Funds moved through a peer-to-peer transfer.",
        "A P2P lending platform was mentioned.",
    ):
        out = extract_technology_signals({"case_text": text})
        assert "p2p_clients" not in out, text
def test_peer_2_peer_matches_and_payment_phrases_excluded():
    assert extract_technology_signals(
        {"case_text": "He shared files over a peer-2-peer network."}
    )["p2p_clients"] == ["peer-to-peer"]
    assert "p2p_clients" not in extract_technology_signals(
        {"case_text": "The investigation tracked peer-to-peer transactions and presentations."}
    )
