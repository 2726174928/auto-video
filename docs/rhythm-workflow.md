# 床品实拍的节奏与跨素材复用

新素材从[技能实操](../skills/bedding-video-style/references/rhythm.md)开始。仓库与独立包共用 scout、arrange 和 rhythm。仓库额外提供归档标签、OpenFilm 时间线、剪辑契约、审查与统一质检。仓库用项目虚拟环境，均从仓库根目录执行。复制模板后按当前项目填值，不能直接运行占位数据。

## 工作顺序

1. `python -m pipeline scout <素材目录> <新取样目录>` 扫描完整库、定位变化、核对失败项。按源 SHA256、大小、修改时间复用未变化档案。抽样是线索，按原速核实候选的入点、受力点和末段。输出收在素材目录外。
2. 文案确认后才调用正常语速配音。确认目录保存文案待审.txt、项目状态.json，设置 copy_approved 和 approved_script_sha256。已有完整语音时，照[试听配置](../configs/audition.example.json)填写许可音乐、淡入淡出和实际时长，运行 `python -m pipeline.audition <试听配置>`。工具会检查句间插入位置和分轨，输出声音节奏复核.json。先听声音再编排，用户确认后将 audio_approved 与 locked_audio_sha256 绑定实际混音。
3. 根据本次声音和帧观察填写[词组](../skills/bedding-video-style/assets/speech.example.json)及[候选](../skills/bedding-video-style/assets/candidates.example.json)。**仓库里** source 改为对应归档标签的字符串 id，tag 指向素材标签 JSON，source_sha256 为原片，master_sha256 为确认母版。独立包用项目相对文件，勿混用。关键证据区间写 required_evidence，能覆盖该区间的候选填 supports。用 event/window 锁定动作。例中的 6 秒只演示字段。
4. `python -m pipeline arrange <候选区间.json> <声音节点.json> <确认混音> --output <编排候选.json>` 比较候选，读取 trim_options、blocked_transitions 和 excluded。选中的一组 key 依次填入[工程配置](../configs/production.example.json)的 arrangement.selected_keys。在 reason 中写清具体依据。早晚入点和替换镜头都要回查上一镜落地、下一镜真实入点与手位。配置内的声音参数来自同版录音和许可音乐记录，voice_raw 可使用等长 voice-placed.wav，此时不再插停顿。
5. 新版目录保存[剪辑约束](editorial-refinement.md)并写入相对路径和 SHA256。配置中其余路径从仓库根解析或用绝对路径。运行 `python -m pipeline prepare <制作配置.json>`。准备阶段校验文案、混音、候选、词组、源片和母版，生成 plan.json、film.html 与前审证据。不要同时提供手排 shots。结构改变后另开版本，保留旧项目。准备完成不等于已渲染。
6. 按本次事实填写审查上下文.json。获授权后用现有 Ark CLI 路由运行 `python -m pipeline.review <项目> pre --routing <本地路由.json>`，核实意见再由 OpenFilm 输出与项目目录同名的 MP4。运行 `python -m pipeline cutproof <项目> <成片>`，逐镜和逐切点核对实际输出，核对冻结和黑场提示。再次运行前换新目录，保留证据。后审使用 post，核对附件和回复的实际读取范围。调用状态不明先核实，不重发。
7. `python -m pipeline rhythm <计划> <成片> --voice <等长旁白> --music <等长伴奏> --output <节奏报告>` 可单独复查历史版本，输出使用新路径。新节奏工程按[统一质检](unified-qc.md)填写源时段、剪辑复核和风险核实，运行 `python -m pipeline qc <项目> <成片> --speech <声音节点.json> --ranges <可用区间.json> --resolutions <风险核实.json>`。技术检查会核对准备清单、分轨和交付检查身份。听辨建议在 rhythm.sound.audition.review 单列，G3 由人类完整视听判断。
8. 画面不变而混音换版时，重新对齐语音、复核节奏和证据。旧版剪辑契约、审查结论和 G3 不能继承。

## 源配音、实际混音与版本确认

仓库与独立包逐字节共用 audio_edit、mixcheck、arrange、scout 和 rhythm。详见[跨商品声音设计与实操](../skills/bedding-video-style/references/sound-sync.md)。仓库命令中的 python 使用本工程 .venv。试听示例中的文本、时间、哈希和响度仅为占位数据。新建项目按以下顺序处理。

1. 已完成的 TTS 任务需保留 request.json、job.json 和 audio.wav。核对批准原文、音色、采样率和原始 PCM 哈希。可用 `source_tts_sha256` 另锁 WAV 文件。`protected_speech` 与 `source_phrases` 填原始录音时间，尚未定位时省略后者。`pause_trims`、`pause_insertions` 也用源时间。完整词组不能跨增删点。插入处上一组终点在静音前，下一组起点在静音后。
2. `python -m pipeline.audition <配置.json>` 在全新子目录写出配音时间映射、声音节奏复核、混音校验和制作记录。有词组时另存试听词组.json，状态为待选。新候选使当前声音选择重新待确认，保留旧版哈希。不要把试听表直接交给编排。取得真实确认后，在项目状态中记录选择依据、audio_approved、locked_audio_sha256 并清除 selection_pending，在独立的新声音节点表中记录相同哈希和确认状态。
3. 回放同格式旧试听时，用 `python -m pipeline.audition <已有试听目录> --audit-existing <新报告.json>`。只读原目录，复核文案、TTS、原曲、采样映射、纯配音、取段和淡化后伴奏。按本地 FFmpeg 复现 PCM，不发送 TTS。旧记录缺少的哈希只标为本次测量，编码器版本和处理参数变化需查明。
4. `python -m pipeline.mixcheck voice.wav music.wav mix.mp3 check.json --master master.wav --premix premix.wav --dry voice.mp3 --gain-db -0.4 --duration 18` 可单独核查全链。使用实际参数。`python -m pipeline.listening <规格.json> <新目录>` 只生成听审材料。规格的 `attachments` 为 label、path、sha256 数组，`question` 为听审问题。`mix_checks` 中按相同 label 填写 voice、music 和可选 master、premix、dry，每项含 path、sha256，另可写 gain_db、duration。证据路径相对规格文件解析。分轨不会自动成为外发附件。
5. 新表使用 `frame_mode: onset_floor`。用 `evidence_phrases` 将证据绑定完整词组序号，`event/window` 检查源动作映射。镜头与词组起声的差值和动作高点时窗分别核对。声音确认后锁定音轨，成片以 AAC 实际音轨复验，左、右、差分及局部残差都要保留。技术通过不替代声音确认和 G3。

## 回归范围

在仓库根目录运行 `python -m unittest discover -s tests -v`。合成素材回归覆盖横拍、旋转标记、混合帧率、中文路径、裁切比例、过期证据、源片变化，以及同长度的错误配音和局部偏移。新商品仍须用本次素材和批准声音重新选段与视听。
