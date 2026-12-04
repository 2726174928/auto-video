# 工程化精修与剪辑复核

适用：已有文案、音轨和实拍源的局部精修。技术检查不等于创作通过；人类G3仍单独记录。

## 制作顺序

1. 把问题定位到成片区间和源区间。区分关键词进入晚、展示时间不足、动作状态跳变和主观节奏；不把“有运动”当“接得顺”。
2. 冻结实际音频哈希，查找足够长且符合动作状态的源片。固定裁切须检查首中末和最不利构图；不能为了凑片长冻结、循环或移到词中切换。
3. 在项目`剪辑约束.json`声明需要被证明的窗口及关键切点。配置`editorial_contract={path,sha256}`交给`pipeline prepare`；路径为项目相对路径。
4. 前审后渲染新版本。运行`python -m pipeline.editorial <project> <video>`，一次解码生成每个实际切点前三帧组与后三帧组（-6/-3/-1、0/+2/+5输出帧）。图片旁保存请求时间及真实解码时间，绑定MP4和plan哈希。
5. 查看图片并填写`剪辑复核.json`。运行原有`pipeline qc`，合并语音、源区间、运动、剪辑窗口和切点复核。输出错误/风险分别记录，不因模型评分或平均分绕过。

`pipeline revise-audio`会将旧声音绑定的契约移入`previous_editorial_contract`，不作为当前复核依据。新混音须重新对齐词组窗口并建立当前契约，否则质检保留`editorial-realignment`风险。

## 数据结构

`claims`每项含id、text、start、end、supporting_sources、min_continuous_seconds、cover_full_phrase。支持源列表必须来自实际已审素材；时间窗口来自本版声音。系统只检查已声明的画面支持区间连续性、覆盖时长，不能自行判断画面是否真的有织纹。最小时长由当次表达目的确定，绝非每片固定1.75秒。

`cuts`每项含from、to、intent、reason。intent可为montage（关联剪辑）或continuous（动作/状态接续）。后者另含match_fields、outgoing、incoming，例如枕头方向、头部接触、眼睛状态。已观察的冲突形成待核实风险，不将文字记录当视觉检测结果。关联剪辑须说明为什么转换，不能用这个标记把已知问题改称通过。

`剪辑复核.json`绑定video_sha256、plan_sha256、contract_sha256，并按`claim-<id>`和`cut-<from>-<to>`保存items。每项记录status=reviewed、reviewer、observation及evidence（项目相对路径、文件SHA256）。证据不存在、被改动或版本不一致均重新待验。图片不能冒充连续观看或听音。

## 回归检查

`python -m unittest discover -s tests -v`

覆盖：词头对齐但核心画面一闪而过、不相关源不能计入支持时长、枕头竖变横仍有运动、换版后切点复核失效、源内容变化、证据文件篡改等。实际花仙子v3另做全帧解码、每镜五点取样、切点六点取样、同音频AAC包哈希比较及前后审。
