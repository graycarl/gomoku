# 练习写一个五子棋 AI

用 Python + Tkinter 实现的 15×15 自由五子棋（五连或长连获胜，无禁手）。AI 默认使用随包附带的自对弈模型：一次前向计算，屏蔽已占据的格子，再按策略分数选点，不运行棋树搜索。也可切换到位棋盘 Negamax 搜索引擎。

## Web 版与 iPad 安装

[打开五子棋 Web App](https://graycarl.github.io/gomoku/)。Web 版保留桌面版的两种 AI、1–5 层搜索、悔棋、新局确认和对局反馈；棋局、模型推理和搜索都在设备上运行，不需要账号。

1. 用 iPad Safari 打开链接，点「分享」→「添加到主屏幕」。如果出现「作为网络 App 打开」，请开启后再添加。
2. 联网从主屏幕图标启动，等页面显示「可离线」。首次需要下载约 15 MiB 的游戏、Python/WASM 运行时、NumPy 和权重。
3. 之后可断网从主屏幕启动，使用任一 AI。关闭后会在本机恢复棋局、引擎和搜索层级；若关闭时 AI 尚未落子，重开会补算。清除站点数据后需重新联网，已清除的棋局无法恢复。

### Web 本地开发

```bash
uv run --locked python web/build.py
uv run --locked python web/serve.py
```

打开 `http://127.0.0.1:8000/gomoku/`。构建产物为 `dist/web/gomoku/`，首次构建会下载锁定版本的运行时；之后可用 `uv run --locked python web/build.py --offline` 复用本机构建缓存。应用不需要 Node.js；[浏览器集成测试](web/tests/README.md)用 Playwright 跑 Chromium 和 WebKit，PR 会自动执行。

首次设置部署时，在仓库的 **Settings → Pages → Build and deployment** 中将 **Source** 设为 **GitHub Actions**。之后合并到 `main` 就会触发部署；也可以在 `main` 手动运行 **Gomoku Web** 工作流。

**iPad 真机验收**：看到「可离线」后开启飞行模式，完全退出再从主屏幕启动；用模型和 5 层搜索各试落子，检查能正常完成一局、横竖屏可触控、悔棋可用，退出重开仍能续局。浏览器测试不替代 iPadOS 主屏幕安装或真机性能验证。

## 环境要求

- [uv](https://docs.astral.sh/uv/)：首次 `uv sync` 时会自动下载并使用 Python 3.13（见 `.python-version`）
- Tkinter 由 uv 安装的 CPython 自带，无需额外安装

## 快速开始

每局从空棋盘开始。玩家执黑先手，可在任意交叉点落下第一子，随后 AI 执白应手。

```bash
uv sync                         # 创建 .venv，安装项目与开发依赖
uv run gomoku                   # 15×15，使用训练好的随包模型
uv run gomoku --engine search   # 启动时使用搜索引擎
uv run gomoku --model path.npz  # 15×15，测试自训权重
uv run gomoku -p                # 开启性能分析，结果写入 /tmp/gomoku/
```

等价入口：`uv run python -m gomoku`。

右上方控制面板显示对局状态。可切换「模型／搜索」而不重开；选用搜索引擎时，可调节「搜索层级」（1–5 层，默认 5 层）。这些设置从下一次 AI 落子起生效，切换引擎或开始新一局时会保留搜索层级。点「悔棋」可回到你上次落子前，终局后仍可使用；点「新一局」只在已有落子且对局未结束时要求确认。AI 思考期间暂时禁用这些操作。

## 自对弈训练

运行游戏只需要 NumPy；只有训练需要额外安装 PyTorch（`train` 依赖组）。训练从浅层搜索引擎的自对弈开始，再用冻结的上一轮模型生成新棋局；训练时用策略候选、子局面价值及浅层战术改善目标，并用实际终局胜负训练价值头。GUI 不使用训练时的战术筛选和前瞻。

```bash
# 本机交付权重的训练参数。--out 必须是新目录。
uv run --group train python -m training.train --out .pi/self-play/reproduce \
  --seconds 1800 --seed 43 --workers 6 --threads 6 --bootstrap-games 2400 \
  --teacher-depth 3 --rounds 4 --games 1600 --epochs 6 --batch 128
uv run gomoku --model .pi/self-play/reproduce/round-04.npz

# 双方用同一批开局各执黑白一次；按需把 --depth 5 换成 --opponent <另一权重>。
uv run python -m training.evaluate gomoku/policy15.npz --depth 5 \
  --seed 91546 --pairs 40 --tactical-games 300
```

训练每轮导出一个可直接运行的 `round-XX.npz` 和 `training.jsonl`。`--seconds` 是墙钟预算（最大 21600 秒），在时间不足时保留已导出的权重。macOS 若可能自动休眠，可在训练命令前加 `caffeinate -i`。随包权重的训练记录、独立评测和限制见[模型报告](training/MODEL.md)。

## 开发命令

```bash
uv run pytest         # 运行测试
uv run ruff check .   # 静态检查
uv run ruff format .  # 格式化
uv run mypy           # 类型检查（strict）
```

## 项目结构

- `gomoku/board.py`：不可变棋盘与落子规则
- `gomoku/score.py`：胜负判定与传统棋形评估
- `gomoku/search.py`：位棋盘评估、战术判断与 AI 搜索
- `gomoku/model.py` / `gomoku/policy15.npz`：神经网络推理和随包训练权重
- `training/`：自对弈生成、PyTorch 训练、独立评测
- `gomoku/app.py`：应用控制器，串联 UI 事件、棋盘状态与后台 AI 计算
- `gomoku/ui.py`：Tkinter 界面
- `gomoku/tcl.py`：修正虚拟环境中 Tcl/Tk 库的查找路径
- `gomoku/__main__.py`：命令行入口（`main()`）
- `tests/`：pytest 测试（不依赖 Tkinter）

## TODO

- [ ] 界面优化
- [ ] 提升模型的多手攻防能力
