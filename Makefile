# Thin wrapper over tasks.py, which is the real implementation and works on
# Windows too. `python tasks.py <target>` is equivalent to `make <target>`.
PY ?= python3

.PHONY: install demo generate run report validate validate-criteo baseline \
        learners schedules serve test test-all clean

install:
	$(PY) -m pip install -r requirements.txt

demo generate run report validate validate-criteo baseline learners \
schedules serve test test-all clean:
	$(PY) tasks.py $@
