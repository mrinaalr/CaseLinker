# Case features on the graph

`ontology/pipeline/features_to_cac.py` writes these stored facts onto the case graph.

| Stored fact | On the graph |
|---|---|
| `multi_defendant_operation` | A case annotation tagged `multi_defendant`. This is not a conspiracy. |
| `evidence_volume` | A case annotation with the stored image, video, message, and storage counts. |
| Admission `themes` | A `uco-core:tag` on that statement. The tag `other` is left off. |
| A charge whose text is a conspiracy count | One `ConspiracyToCommitCSA` event. The charge itself stays a charge. |

`severity_indicators` are CaseLinker's own rank of phrases and ages in the release. They are not written by this mapping. A case that already has `severityLevel` because it has one core event is unchanged.
