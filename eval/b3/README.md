# B3 评测题集（冻结）

12 题主评测（三层各 4 题）+ B2 6 题回归组，试点前冻结
（设计稿 `docs/design-gen-b3-design.md` H8/H10）。

- `manifest.toml`：冻结清单，每题 killable 分母固定，
  重分类须带独立复核记录。
- `questions/<spec_id>/`：`spec.md`（模型可见，只写可观测
  行为）、`gold/`（金 RTL + 金 TB，评测侧）、`mutants/`
  （6 个单点变异体，评测侧）、`traceability.md`
  （规格语义项 ↔ 金 TB 检查点 + 未覆盖项）。
- `preregistration.md`：运行协议、成本模型、抽查与签核
  标准。正式评测（B3e）须另行批准，本目录不授权运行。
- `report-template.md`：B3e 报告模板。
- 校验与自检：`src/gen/evalset.py`（manifest 校验、泄漏
  检查、freeze_digest、金 pass/变异体被杀自检）。
