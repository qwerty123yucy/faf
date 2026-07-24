.PHONY: check test integration package verify-package

check:
	PYTHONPATH=src python3 -m py_compile src/faf7/*.py tools/*.py tests/*.py

test:
	PYTHONPATH=src:tests python3 -m unittest discover -s tests -p 'test_*.py' -v

integration:
	test -n "$(ISABELLE_ROOT)"
	PYTHONPATH=src:tests python3 tests/integration_isabelle.py --isabelle-root "$(ISABELLE_ROOT)"
	PYTHONPATH=src:tests python3 tests/integration_isabelle.py --isabelle-root "$(ISABELLE_ROOT)" --development
	PYTHONPATH=src:tests python3 tests/integration_isabelle.py --isabelle-root "$(ISABELLE_ROOT)" --c-claim
	PYTHONPATH=src:tests python3 tests/integration_isabelle.py --isabelle-root "$(ISABELLE_ROOT)" --oracle

package:
	PYTHONPATH=src python3 tools/package_manifest.py generate

verify-package:
	PYTHONPATH=src python3 tools/package_manifest.py verify
