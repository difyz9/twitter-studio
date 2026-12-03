PY ?= .venv/bin/python
PIP ?= .venv/bin/pip
NPM ?= npm
FRONTEND := frontend
PORT ?= 8799

.PHONY: install test dev stop check web-install web-dev web-build web-typecheck \
	run-search run-users run-compose run-publish run-engage run-all \
	run-search-live run-users-live run-compose-live run-publish-live run-engage-live run-all-live

install:
	python3 -m venv .venv
	$(PIP) install -r requirements.txt

test:
	$(PY) -m pytest -q

dev:
	$(PY) -m uvicorn app.main:app --host 127.0.0.1 --port $(PORT) --reload

stop:
	@command -v lsof >/dev/null || { echo "停止失败：需要 lsof" >&2; exit 1; }; \
	pids=$$(lsof -nP -t -iTCP:$(PORT) -sTCP:LISTEN); status=$$?; \
	if [ $$status -gt 1 ]; then echo "停止失败：无法检查端口 $(PORT)" >&2; exit 1; fi; \
	if [ -z "$$pids" ]; then echo "端口 $(PORT) 没有运行中的服务"; exit 0; fi; \
	root=$$(pwd -P); target=""; \
	for pid in $$pids; do \
		cmd=$$(ps -p "$$pid" -o command=) || continue; \
		case " $$cmd " in \
			*" -m uvicorn app.main:app "*|*" uvicorn app.main:app "*|*" /uvicorn app.main:app "*) ;; \
			*) continue ;; \
		esac; \
		cwd=$$(lsof -a -p "$$pid" -d cwd -Fn | sed -n 's/^n//p'); \
		if [ "$$cwd" = "$$root" ]; then target="$$target $$pid"; fi; \
	done; \
	if [ -z "$$target" ]; then echo "停止失败：端口 $(PORT) 被其他进程占用，未发送信号" >&2; exit 1; fi; \
	for pid in $$target; do \
		kill "$$pid" || { echo "停止 PID $$pid 失败" >&2; exit 1; }; \
	done; \
	i=0; \
	while lsof -nP -t -iTCP:$(PORT) -sTCP:LISTEN >/dev/null 2>&1; do \
		i=$$((i + 1)); \
		if [ $$i -ge 50 ]; then echo "停止超时：端口 $(PORT) 仍被占用" >&2; exit 1; fi; \
		sleep 0.1; \
	done; \
	echo "Studio 服务已停止（端口 $(PORT)）"

web-install:
	cd $(FRONTEND) && $(NPM) install --no-audit --no-fund

web-dev:
	cd $(FRONTEND) && $(NPM) run dev

web-build:
	cd $(FRONTEND) && $(NPM) install --no-audit --no-fund && $(NPM) run build

web-typecheck:
	@if [ -d $(FRONTEND)/node_modules ]; then \
		cd $(FRONTEND) && $(NPM) run typecheck; \
	else \
		echo "跳过 web-typecheck：frontend/node_modules 不存在，先执行 make web-install"; \
	fi

run-%:
	$(PY) -m app.cli run $* --once

run-%-live:
	$(PY) -m app.cli run $* --once --live

check:
	$(PY) -m compileall -q app
	$(PY) -m pytest -q
	@$(MAKE) --no-print-directory web-typecheck
