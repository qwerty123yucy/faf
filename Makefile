.PHONY: check test integration-isabelle

check:
	PYTHONPATH=src python3 -m py_compile src/faf/*.py tools/*.py tests/*.py

test:
	PYTHONPATH=src:tests python3 -m unittest discover -s tests -p 'test_*.py' -v

integration-isabelle:
	test -n "$(ISABELLE_ROOT)"
	PYTHONPATH=src:tests python3 tests/integration_isabelle.py --isabelle-root "$(ISABELLE_ROOT)"
