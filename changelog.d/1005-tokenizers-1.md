Changed

* **The local embedding model runs on tokenizers 1.0 (issue #1005).** `llm-proxy/local_model.py` sets truncation through the new `Truncation` object and encodes with the compiled tokenizer. The vectors are identical to 0.23.3's, so stored memories stay comparable; `llm-proxy/tests/test_local_embeddings.py` pins token ids recorded with 0.23.3, the 512-token cut included. **Upgrade:** rebuild the proxy image (`docker compose build llm-proxy`).
