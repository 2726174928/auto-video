# 换素材时怎样建立节奏

先看本次商品能让人看见什么，再写文案和挑动作。由执行者生成档案、观察记录、哈希和配置。用户给出素材位置和目标后，按约定分别确认新文案和新试听。不要把填表工作转给用户。

## 从素材决定拍法与声音

|观察到的素材|优先尝试|回看片段|
|---|---|---|
|素色、低照度、动作少|用光线掠过褶皱、压痕恢复、远近关系表现层次。开头先交代人的处境|暗部能否分开，慢移是否真的增加信息|
|纹样密集、颜色鲜明|先给整床比例，再保留一个连续的受光或展开过程|口播提到图案时是否能看清，切走是否太早|
|有抛、铺、翻等大动作|挑一个最有意义的起落，与小动作或静下来的段落相接|相机晃动是否冒充高点，同一个动作是否演了两次|
|全是细节或无人物|从大小、正反面、光照或触点变化讲清一件事|不虚构使用姿态。关键证据缺失就换论点或列出缺镜|
|片段短或几乎同构图|保留能看清的段落，减少重复的词组或换源|文案已锁时先尝试跨词组长镜，不能靠重复源、定格或变速填满|

每版提出一个具体观看理由，写出开场变化、核心可见证据、转折和落点。它们可以发生在同一镜。重音与停连要有区别，避免平均读完再统一补静音。对照纯旁白、音乐段落和混音。若声音已锁，先调整源入出点和用源。记录必须改声音的理由，取得新版本确认后重建词组、计划和复核。

## 本地流程

试听前按[声音设计与混音核验](sound-sync.md)确定本稿的连读、转折、重音与音乐回应。先保存源词组和保护区间，再核验编辑后分轨、无损母版和实际压缩试听。不同声音按相同文意各自定位，保留原始时间映射。

以下示例在项目目录运行，`<S>` 替换为技能 scripts 的绝对路径。先从上一级初始化。使用当前项目 Python 环境。命令分阶段执行，不能整段无条件连跑。

```text
python <S>/project.py init --project product-v1
cd product-v1
python <S>/project.py doctor --project .
python <S>/scout.py <本次原始素材目录> verification/scout-v1
```

1. 新的扫描输出放在素材库以外，核对 index.json 的失败项、相对路径、字节、修改时间和 SHA256。逐条看联系表，包括未用过的源文件。4 fps 峰值只定位变化，闪光、推镜和抖动也能触发。对入选动作加密抽帧并按原速核实。将拟用文件放在 input，保留原文件。原片若需转色，先核对实物、首中末及受光极值，生成固定处理的 BT.709 SDR 母版。避免跨商品沿用 LUT。
2. 填写 brief 的目标和观察。文案确认后保存 UTF-8 的 copy.txt，在 brief.json 写入一致的 copy、copy_locked 和 approved_script_sha256，保留末尾换行。用当前获授权音色、正常语速和 Pixabay 已获许可的连续取段做独立试听。填好曲目来源、授权、取段和淡入淡出。下面的秒数仅演示参数，分轨需和混音等长同起点。

```text
python <S>/listen.py audio/voice.wav audio/music.wav audio/mix.mp3 verification/listen-v1.json --fade-in 0.2 --fade-out 1.5
```

3. 试听报告检查 20 ms 低电平区间、连续近等长停顿、去淡入淡出后的音乐电平跨度、活跃口播与音乐电平接近的位置。按时码回听，不能据此断言遮字、发音或情绪。用户确认后才写 locked_audio_sha256。可在 brief.music.fades 写 in_seconds、out_seconds、tail_silence_seconds 供成片复测。SHA256 使用小写十六进制，按实际文件字节计算。
4. 参照 [声音示例](../assets/speech.example.json) 和 [候选示例](../assets/candidates.example.json) 新建 speech.json、candidates.json。示例 6 秒只演示字段，正式项目默认 15–30 秒。两个文件的 audio_sha256 必须匹配批准混音。词组按真实声音顺序填写，注明定位方法。先看候选源帧，再比较可行编排。

```text
python <S>/source_preview.py input/a.mp4 verification/a-v1 --start 0.3 --end 2.72 --count 10
python <S>/arrange.py candidates.json speech.json audio/mix.mp3 proposals-v1.json
```

## 候选字段与取舍

- `fps/duration` 确定整帧片长。`intent/contrast` 写观看理由、变化和收束。`script` 填已确认原文。`key` 在本项目内唯一。独立包的 `source` 是项目相对文件，`source_sha256` 对应这个文件。如果使用母版，另填原片的 `original_sha256` 防止不同转码重复用源。
- `span: [i,j]` 从第 i 个词组起声到第 j 个起声之前，编号从 0 开始。0 对应片头，j 等于词组数时延伸到音乐结束。声音留白归上一镜。新表用 `frame_mode: onset_floor` 取包含起声的帧，旧表未填时保留最近整帧。一个镜头可跨多个词组。`required` 只列必须切开的起声序号。
- `evidence_phrases` 把证据名映射到完整词组的序号。例如示例中的纹路绑定第 2 号词组，时窗随该组起止变化。跨末帧也须有 `supports`。固定时间区间用 `required_evidence`，同一证据名只选一种写法。
- `usable` 是实际检查过的可用源秒数范围，`in` 是源入点。需要动作对词时成对填写源秒数 `event` 与成片秒数 `window`。映射方式为本镜成片起点加源动作时间减源入点。动作必须完整落在目标时窗里。另用 `required_evidence` 定义产品证据的成片时段，只有明确标记 `supports` 的镜头可覆盖相应区间。重要纹样另核对连续辨认时长。
- `entry/action/landing` 写入镜动作、变化、结束状态和交接。`angle/scale/focus/purpose/observation` 写真实机位、景别、对象、信息增量和实际查看范围。`energy` 选 quiet、active、accent。只有需要保持状态时填写相邻的 `match_out/match_in`，如手位、被角方向、坐卧状态。状态字段只能核对已记录的事实。
- 竖拍按显示旋转处理。横拍或固定构图变化先运行 source_preview，可加 `--crop-zoom 1.1 --crop-x 0.48 --crop-y 0.5`。坐标为旋转后整幅的归一化中心，zoom 1 为填满竖屏。检查关键主体和最不利帧，填写 `crop`、`crop_reviewed: true`、`crop_review_note`、`crop_review_report`（项目相对 preview.json）及其 `crop_review_sha256`。预览窗口须覆盖整段，用同一几何参数渲染。颜色标记缺失、HDR 或非方形像素须先准备核实过的母版。
- `choices` 给出可回看的不同方案。优先比较开头是否有理由继续看、证据是否清晰、动作和注意力能否接上。三镜近等长、重复动作或景别只作排序提示。把选中方案的 key 顺序写回 `selected_keys`，更换源后同步修正相邻镜的落地说明。查看 `trim_options` 给出的可行范围与试看片段，逐帧确认后再改入点。
- 无解时检查 `excluded/blocked_transitions/furthest_boundary`，补充源区间、换源或重组词组。搜索每个边界保留至多 256 条历史，`pruned` 表示结果可能不穷尽。不可擅自挪动已确认语音、放宽产品证据或重复镜头。

## 从前审到交付

```text
python <S>/render_cut.py . audio/mix.mp3 pre-v1.json --plan-only
python <S>/project.py packet --project . --stage pre --plan pre-v1.json --media audio/mix.mp3 --media verification/a-v1/contact-sheet.jpg
```

前审补齐每个拟用源的取景图、当前事实、分轨和完整约束。packet 只生成本地材料。按授权使用已配置的豆包审查渠道，分别核实意见和能读到的范围。修改计划需重做相应材料。确认已达到渲染阶段后再执行。

```text
python <S>/render_cut.py . audio/mix.mp3 output/review-v1
python <S>/rhythm.py output/review-v1/plan.json output/review-v1/review.mp4 verification/rhythm-v1.json --voice audio/voice.wav --music audio/music.wav
python <S>/motion_audit.py output/review-v1/review.mp4 output/review-v1/plan.json verification/motion-v1.json
python <S>/project.py packet --project . --stage post --plan output/review-v1/plan.json --media output/review-v1/review.mp4 --media output/review-v1/actual.wav
```

独立渲染输出原速硬切 1080×1920/30、H.264 与 AAC，保留 plan.json、五槽脚本和从本片提取的 actual.wav。计划可修改后重出。原生可编辑时间线由目标机编辑器另行生成，有仓库时优先使用 OpenFilm 工作流。分轨缺失时可省略两个分轨参数，听辨范围另记。

按 [动作检查](action-continuity.md) 复核镜内头中尾和相邻切点。结合 rhythm 定位连续弱变化、相似构图、近等长和同强度段落。它排除切点并扣除整体亮度位移，不能自动区分镜头晃动和人的动作。先看整段，再决定换源、提前离开或保留真实收束。按 [精修复核](editorial-refinement.md) 检查实际输出、整理后审和验收记录。换版使用新目录，G3 保持待验，直至人类对同一文件完整视听。
