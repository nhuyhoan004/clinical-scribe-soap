.PHONY: run test lint format typecheck check ci fix health clean

run:
	uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

test:
	pytest tests/ -v

lint:
	ruff check src/ tests/

format:
	ruff format src/ tests/

typecheck:
	mypy src/

check: lint format-check test

# Đúng thứ tự các cổng mà job `lint-and-test` trong .github/workflows/ci.yml chạy, để một
# lần chạy ở máy mình cho cùng kết quả với CI. `check` ở trên chạy `test` bằng
# pytest thường; `ci` thêm alembic vì migration hỏng cũng làm CI đỏ trước pytest.
ci: lint format-check
	alembic upgrade head
	pytest tests/ -v

# Sửa được gì thì sửa, thay vì chỉ báo lỗi. Chạy cái này TRƯỚC khi push: cổng
# lint của CI chặn deploy, nên một import lệch thứ tự cũng đủ giữ một PR đã
# xanh về mặt test không lên được production.
fix:
	ruff check --fix src/ tests/
	ruff format src/ tests/

format-check:
	ruff format --check src/ tests/

health:
	python -c "from fastapi.testclient import TestClient; from src.main import app; assert TestClient(app).get('/health').status_code == 200"

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
