# 冷库压缩机检修排序规范

## 运行方式

使用交接读数在第 590 分钟为北区冷库排班。运维主管先审阅异常边缘证据，再按机组冗余和班组空档确认短停检修。样例是受控合成流水，包含冲突修订、迟到上报、单位混用、化霜干扰和未完成验修。`capacity` 代表本次最多安排多少台停机，默认为四台。

## 模型与限制

历史窗口按半开区间切分，单机样本不足时回退到设备族基线。压力和振动各用中位数及 MAD 估计中心及波动，波动下限来自仪表分辨率。告警输入是按量纲归一化的压力和向上振动偏离，使用稳定 sigmoid 转成排序分数；样例中的默认曲率和阈值是演示班组策略。超过训练范围的读数先人工量测。单条告警不会派工。

训练历史和在线评分共用同一把量尺（`chillwatch.scales`）：压力统一为 kPa，振动统一为 mm/s，数值先归一化再进入基线拟合和偏差修正。交接读数若注明 `vibration_scale`（例如 `um/s`），先换算成 mm/s 再送评分。

换表机组不直接把新表读数接旧表历史。现场换表是事实，偏差要由换表前后的**同一工况交叠点检**证实：

- 交叠点不少于三个、落在同一工况、且相邻偏差的离散不超过仪表分辨率的两倍时，结论记为 `BIAS_VERIFIED`，新表读数按中位偏差修正后继续进入持续告警判定；
- 交叠点不足、跨工况或离散过大时，结论记为 `BIAS_UNVERIFIED`，该通道读数只进复核；
- 同一机组只要还有未换（参考）通道能触发持续告警，仍照常确认，未核实通道单独挂复核；
- 交班之后才补录的校准记为 `LATE_CALIBRATION_SEALED`，不参与本班结论，只保留“若当时已知会怎样”的对照。

排程按分数、作业截止分钟、设备编号排序，班组占用与冷区停机区间都用半开区间计算。没有独立备用压缩机的维护工单不得自动排入。班次复盘只使用完成且截止前可用的现场结果，把空分桶和无阳性批次显式标成不可计算。

## 业务输出

交接校验逐笔保留处理码。排程表展现机组、冷区、峰值评分、连续次数、复核读数、告警证据、班组、停机分钟及原因。评分曲线按机组汇总有效读数，完全无评分机组在该曲线上显示零。校准诊断只用于该班次的模型核对，五个分段保留样本数、预测均值、实际故障比例和误差。页面底部的「告警证据与点检样例」同时给出换表核验结论、可复查的交叠点检样例，以及交班后补录校准的封存记录。


## 输入记录

### 交接读数

- `unit` 类型 `str`。
- `minute` 类型 `int`，有效范围 0–10000000。
- `reported` 类型 `int`，有效范围 0–10000000。
- `pressure` 类型 `float`，有效范围 0–3000。
- `scale` 类型 `str`。
- `vibration` 类型 `float`，有效范围 0–100000。
- `vibration_scale` 类型 `str`，可选，默认 `mm/s`，可用 `um/s`。
- `defrost` 类型 `bool`。
- `revision` 类型 `int`，有效范围 1–200。
### 历史工况

- `unit` 类型 `str`。
- `family` 类型 `str`。
- `minute` 类型 `int`，有效范围 0–10000000。
- `pressure_kpa` 类型 `float`，有效范围 0–2200。
- `vibration` 类型 `float`，有效范围 0–60。
- `defrost` 类型 `bool`。
### 稳健异常

- `unit` 类型 `str`。
- `minute` 类型 `int`，有效范围 0–10000000。
- `pressure_kpa` 类型 `float`，有效范围 0–2200。
- `vibration` 类型 `float`，有效范围 0–100000。
- `vibration_scale` 类型 `str`，可选，默认 `mm/s`。
- `defrost` 类型 `bool`。
### 持续告警

- `unit` 类型 `str`。
- `minute` 类型 `int`，有效范围 0–10000000。
- `alarm` 类型 `bool`。
- `eligible` 类型 `bool`。
- `reason` 类型 `str`。
- `duty` 类型 `str`。
- `review_channels` 类型 `list[str]`，可选，换表偏差待核的通道。
- `evidence_basis` 类型 `str`，可选，该读数采用的证据来源。
### 换表核验

#### 换表事实

- `unit` 类型 `str`。
- `channel` 类型 `str`，取值 `pressure` 或 `vibration`。
- `at` 类型 `int`，新表生效分钟。
- `old_meter` 类型 `str`。
- `new_meter` 类型 `str`。
#### 校准记录

- `unit` 类型 `str`。
- `channel` 类型 `str`，取值 `pressure` 或 `vibration`。
- `recorded` 类型 `int`，记录分钟；晚于交班时刻视为迟到校准。
- `revision` 类型 `int`。
- `old_meter` 类型 `str`，必须与换表事实一致。
- `new_meter` 类型 `str`，必须与换表事实一致。
- `overlap` 类型 `list[object]`，每项含 `minute`、`duty`、`condition`、`old`、`new`、`defrost`。
### 停机排程

- `unit` 类型 `str`。
- `rack` 类型 `str`。
- `decision` 类型 `str`。
- `driver` 类型 `str`。
- `runtime` 类型 `int`，有效范围 1–180。
- `priority` 类型 `float`，有效范围 0–100。
- `has_backup` 类型 `bool`。
- `allowed_start` 类型 `int`，有效范围 0–10000000。
- `allowed_end` 类型 `int`，有效范围 0–10000000。
### 班次复盘

- `unit` 类型 `str`。
- `minute` 类型 `int`，有效范围 0–10000000。
- `score` 类型 `float`，有效范围 0–1。
- `alarm` 类型 `bool`。
- `inspected` 类型 `bool`。
- `confirmed` 类型 `bool`。
- `measured` 类型 `int`，有效范围 0–10000000。

## 复查证据

运行结果的 `reconciliation` 保存读数缺档、参考窗漂移计量、换表核验结论（`meter_swap`）、交叠点检样例（`meter_swap_samples`）、迟到校准封存账本（`meter_swap_ledger`）、换表前后触发对照（`meter_swap_counterfactual`）、不同阈值的触发对比、持续告警起止、停机计划验算及按班组数重试的候选排程。备用设备、区间冲突和工单截止仍由同一现场约束负责。替代排程优先覆盖高分告警，其次比较工单数和累计完成分钟。历史阈值试算保留未查获成本、误检成本与已确认故障召回区间，仅用于有现场结单结果的样本。
