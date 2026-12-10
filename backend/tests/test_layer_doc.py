"""Schema tests for reference layer support in the document contract."""

from __future__ import annotations

from app.schemas.layer_doc import LayerDocument, LayerNode


def test_reference_role_survives_document_round_trip() -> None:
    """A reference layer keeps its role through validation and serialization."""
    document = LayerDocument(
        layers=[
            LayerNode(name="Style Reference", role="reference", visible=False),
        ]
    )

    dumped = document.model_dump(mode="json")
    restored = LayerDocument.model_validate(dumped)

    assert restored.layers[0].role == "reference"
    assert restored.layers[0].visible is False
    assert dumped["layers"][0]["role"] == "reference"
