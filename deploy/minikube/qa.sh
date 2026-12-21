#!/bin/sh
set -eu
exec .venv/bin/python deploy/minikube/qa.py "$@"
