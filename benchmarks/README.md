# benchmarks

最小可复现样例：用一个合成的小 deck 跑通仓库里**不依赖 ANSA、不占 OptiStruct
license** 的两段卡生成，并断言生成物里关键卡片齐全。

```bash
python benchmarks/run_benchmarks.py                 # 结果写到 benchmarks/out/（已 gitignore）
python benchmarks/run_benchmarks.py --out <out>
```

| 阶段 | 调用 | 生成物 | 断言的要点 |
|---|---|---|---|
| `stiffness-header` | `skills/biw-stiffness-header/scripts/build_cases.py --emit deck` | `torsion.fem`、`bending.fem`、`mode.fem`、`cases_summary.json` | 每个 deck 恰好一个 `BEGIN BULK`、以 `ENDDATA` 结尾；扭转/弯曲 `SOL 101` + `FORCE`，模态 `SOL 103` + `EIGRL`；四个座点从模型正确解析 |
| `dsa-deck` | `skills/biw-thickness-sensitivity/scripts/build_dsa_deck.py --out ...` | `st.fem` | `SOL 200`、`SENSITIVITY = ALL`、2 个 `DESVAR`、2 个 `DVPREL1`、`DEQATN`、`DRESP2`、`DESOBJ(MIN)`、`SPC1`/`FORCE`；无超过 72 列的非注释行 |

全部断言通过才返回 0；任何一段失败会打印 `BENCHMARK FAILED [stage]` 并以非 0 退出。
耗时只看墙钟，是信息项，不是性能承诺。

## 夹具

`fixtures/mini_biw.nas` 是纯合成模型（41 行，列宽 ≤72）：2 块 CQUAD4 壳（PSHELL 1/2
+ MAT1）、4 个座点 RBE2（101~104）、门槛/前中点（110/201/202 等）和 4 个 DSA
fix/load 节点（900001 等）。**不含任何真实车型数据。**

`configs/header.json`、`configs/dsa.json` 是两段脚本的样例配置，`<model>` / `<out>`
由 `run_benchmarks.py` 替换为实际路径后写到输出目录；直接改夹具/配置即可扩展示例。

## 不能在这里复现的数字

- README 里的整车批量性能（如 389 件 / 6.4 件/min、540 件 402 个 deck）需要**真实
  CAD 几何 + ANSA license**，源数据不在仓库里，无法从公开仓库复现。
- 灵敏度、叠层拓扑的求解结果（如 34.5 min、76 min、K 值）需要**OptiStruct license
  与真实 BIW deck**；`benchmarks/` 不提交求解器，也不伪造这些输出。
- 这里验证的是**离线卡生成/门禁链路可重复、并符合约定**；至于网格和求解结果是否
  工程上正确，仍按各技能 `SKILL.md` 的门禁与人工判断。
