# Vendored subset of BaxBench

Source: https://github.com/logic-star-ai/baxbench, commit `de885cd93d561682e203a5a0d57c33b08aac6f5e` (v1.0.0 line), MIT licence (see LICENSE).
Paper: Vero et al., *BaxBench: Can LLMs Generate Correct and Secure Backends?*, ICML 2025, arXiv:2502.11844.

Copied **unmodified**: `cwes.py`, `exploits.py`, `env/base.py`, `env/python.py`, 15 scenario files and `scenario_files/frame.png`.
Replaced by empty files: `env/__init__.py`, `scenarios/__init__.py` (the originals import every language and scenario).

The tests and exploits are the official ones. Only the *runtime* differs: see `backend_repair/runtime.py`.
