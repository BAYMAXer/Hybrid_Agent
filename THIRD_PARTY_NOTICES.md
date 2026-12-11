# 第三方声明

## Agent S4

`shadow_interface/` 沿用 Simular AI 的 Agent-S 初始种子，按 Apache License 2.0 发布。来源是提交 `fa8a86a866b85e6a98f15376382a98dcc22d3140` 的 `osworld_setup/s4/seeds/combined/`。本目录适配了 CLI 入口、Windows GUI 和可访问性实现、视觉定位端点及 Playwright 浏览器接口，保留上游的 OOXML 读取实现。`pdf` 和 `docs` 的公开接口参考 `qwen_syn30v15_fixed` 的 `if-005` 归档。 [上游 Seed Interface](https://github.com/simular-ai/Agent-S/tree/fa8a86a866b85e6a98f15376382a98dcc22d3140/osworld_setup/s4/seeds/combined) · [上游许可证](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/LICENSE) · [if-005 归档](https://huggingface.co/datasets/TobyYang7/shadow-interface-evolution-trajectories/tree/main)

## 安装时获取的组件

- **Prime Agent `v0.10.5`**，Prime Intellect Ltd.，MIT License。发行包提供自己的许可证和第三方声明。 [发行页](https://github.com/PrimeIntellect-ai/prime-agent/releases/tag/v0.10.5) · [许可证](https://github.com/PrimeIntellect-ai/prime-agent/blob/v0.10.5/LICENSE)
- **llama.cpp `b12648`**，The ggml authors，MIT License。 [发行页](https://github.com/ggml-org/llama.cpp/releases/tag/b12648) · [许可证](https://github.com/ggml-org/llama.cpp/blob/b12648/LICENSE)
- **Qwen3.5-2B GGUF**，由 Unsloth 发布的 Qwen 模型量化权重及视觉投影文件，模型卡声明 Apache License 2.0。安装使用固定修订 `f6d5376be1edb4d416d56da11e5397a961aca8ae`。 [模型卡](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF)
- **pypdfium2**，Python 绑定和预构建 PDFium，由 `pip` 安装。相关许可随发行包提供。 [pypdfium2 许可说明](https://pypi.org/project/pypdfium2/#licensing)

Python 依赖的许可信息随各自的发行包安装。

- **Playwright Python `1.66.0`**，Microsoft，Apache License 2.0。安装脚本通过 Playwright 安装匹配的 Chromium。 [Playwright Python 发布记录](https://pypi.org/project/playwright/1.66.0/)
