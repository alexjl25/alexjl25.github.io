.PHONY: build serve test
build:
	python3 manage.py build
serve: build
	python3 -m http.server 8000 --bind 127.0.0.1 --directory public
test:
	python3 -m unittest discover -s tests -v
