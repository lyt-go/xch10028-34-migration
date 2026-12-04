.PHONY: install backend frontend test-migration

install:
	cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
	cd frontend && npm ci

backend:
	cd backend && ./run.sh

frontend:
	cd frontend && npm run dev

# 样包关系迁移端到端测试（标准库自启 uvicorn，使用临时 SQLite，不污染 runtime 数据）
test-migration:
	cd backend && .venv/bin/python -I tests/e2e_sample_package_migration.py
