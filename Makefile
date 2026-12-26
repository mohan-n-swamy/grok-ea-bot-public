.PHONY: start

.env:
	cp .env.example .env

start: .env
	rm -rf ./turiya-assistant-demo
	bin/turiya-assistant demo --out ./turiya-assistant-demo
	bin/turiya-assistant ask --vault ./turiya-assistant-demo "What do I owe Priya?"
	bin/turiya-assistant boot --vault ./turiya-assistant-demo
	python3 bin/ea-demo.py
	python3 -m unittest discover -s tests
