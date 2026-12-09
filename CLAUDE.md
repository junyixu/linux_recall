# CLAUDE.md

在 KDE Plasma 6 (KWin Wayland) 上自建一个 Windows Recall 式的工具：定时或按快捷键截取活动窗口，记录窗口信息、浏览器网址和 OCR 文字，每次截图存成一张 WebP 加一个 JSON。采集部分自己写、可审计；索引和检索以后复用成熟组件（SQLite FTS5）。

- `ref/` 是参考用的 OpenRecall、screenpipe 源码（被 gitignore），只读，不要改
- 面向用户的文档：`README.md`（英文，讲原理，GitHub 首页）和 `README.zh-CN.md`（中文，详细用法：安装、jq 查询、搜索、去重统计）；改了 JSON 字段或命令行参数，两份 README 里的例子都要同步更新

## 环境

- Arch Linux，Plasma / KWin 6.7.5 Wayland，三块显示器、混合缩放（DP-2 ×2 竖屏、DP-1 ×1.95、eDP-1 ×2）
- Python 3.14，用 uv 管理：`uv sync`、`uv run ...`。`.venv/pyvenv.cfg` 设了 `include-system-site-packages = true`，用的是 pacman 装的 `python-openvino`（不在 `uv.lock` 里）；venv 里的包优先。重建 venv 要用 `uv venv --system-site-packages`
- 系统依赖：`spectacle`、`plasma-browser-integration`（浏览器里也要装对应扩展）；`jq`、`fzf`、`magick`、kitty 用于搜索
- `PADDLEOCR_TOKEN` 定义在 `~/.config/environment.d/74-api-keys.conf`，所以快捷键和 systemd 启动的进程都能拿到

## 常用命令

```sh
uv run linux-recall-capture [--mode window|fullscreen|monitor] [--full-res] [--no-ocr] \
    [--ocr-timeout 60] [--cloud-ocr unmetered|always|never] [--no-notify] [--trigger test] [--data-dir DIR]   # 截一次（快捷键跑的就是它）
uv run linux-recall-daemon --interval 60 --threshold 0.95 [--cloud-ocr unmetered|always|never] [-v]  # 定时截图 + 去重
uv run linux-recall-click [--timeout 60]                                 # Click to Do（快捷键 Meta+Alt+C）
uv run linux-recall-usage [--today] [--daily] [--by detail] [--json]     # 从 daemon.jsonl 统计各程序用了多长时间
uv run python -m linux_recall.kwin            # 打印活动窗口和各显示器信息
uv run python -m linux_recall.apps.browser    # 打印活动浏览器标签的 URL
./scripts/install-hotkey.sh              # 注册 Meta+Alt+R（截图）和 Meta+Alt+C（Click to Do），CAPTURE_KEY/CLICK_KEY 可改
source scripts/lr.zsh                    # lr-search / lrf（fzf，kitty 里预览高亮截图）/ lr-highlight

systemctl --user restart linux-recall            # 改了 Python 代码后必须重启，daemon 才会用新代码
journalctl --user -u linux-recall -f -o cat      # daemon 每轮一行 KEEP/SKIP + 相似度
journalctl --user -t linux-recall-capture        # 快捷键启动时的输出
qdbus org.kde.kglobalaccel /component/net_local_linux_recall_capture_desktop \
    org.kde.kglobalaccel.Component.invokeShortcut _launch   # 不按键地测试快捷键路径
```

- 测试时用 `--data-dir` 指向临时目录，不要往真实数据目录里写测试截图；daemon 测试会往真实的 `~/.cache/linux_recall/daemon.jsonl` 追加记录，测完要清理
- `systemd/linux-recall.service` 的 `ExecStart` 是 AUR 包的 `/usr/bin/linux-recall-daemon`；源码运行时用 `systemd/uv.conf` 这个 drop-in 改成 `.venv` 里的（用 `%h` 表示家目录，仓库是公开的，不写死 `/home/junyi`）。`~/.config/systemd/user/` 里的 unit 和 drop-in 都是**拷贝**，不是软链接：改了仓库里的要重新 `cp`，再 `systemctl --user daemon-reload`
- `scripts/install-hotkey.sh` 在仓库里用 `.venv/bin/` 下的命令，装成 AUR 包（`/usr/bin/linux-recall-install-hotkey`）时用 PATH 里的
- deb 包：推送 `v*` tag（必须和 `pyproject.toml` 的 `version` 一致）后，`.github/workflows/deb.yml` 跑 `scripts/build-deb.sh` 并建 GitHub Release。Debian 没有 `onnxruntime` / `rapidocr`，所以包里自带 uv 管理的 Python 和按 `uv.lock` 装的 venv（`/usr/lib/linux-recall`），RapidOCR 模型在构建时下载好。venv 里是绝对路径，脚本要 sudo 直接在 `/usr/lib/linux-recall` 构建，不要在本机跑；加了文件（脚本、unit 等）要同时改 `build-deb.sh` 和 AUR 的 PKGBUILD
- 改了包名或 entry point 后要 `uv sync --reinstall-package linux-recall`，普通 `uv sync` 不会重建

## 命名与路径

所有对外可见的名字都用 `linux_recall`，不要用单独的 `recall`（容易跟别的程序混）。路径统一从 `linux_recall/paths.py` 取：

- 数据：`~/.local/share/linux_recall/captures/YYYY-MM-DD/<id>.webp` + `<id>.json`
- 缓存（随时可删）：`~/.cache/linux_recall/`
  - `capture.log`：快捷键截图的日志
  - `daemon.jsonl`：daemon 每轮的决定（keep/skip、相似度），用来统计去重效果
  - `preview/`：`lrf` 生成的高亮预览图
  - 截图过程中的原始分辨率图片、KWin 临时脚本（用完即删）
  - `pending/`：daemon 等待后台 OCR 的原图（`<id>.webp` + `<id>.job.json`），识别完即删，最多 1500 张（每张约 0.35 MB）；快捷键截图不用云端时也放进来
- 快捷键 desktop 文件：`~/.local/share/applications/net.local.linux-recall-{capture,click}.desktop`
- Click to Do 的页面和截图：`~/.cache/linux_recall/clicktodo/`（一天后自动删除），日志 `~/.cache/linux_recall/clicktodo.log`

## 代码结构（`linux_recall/`）

- `capture.py`：`take()` 和 `save()`，快捷键入口 `main()`
  - `take()`：活动窗口（约 50 ms）→ 浏览器 URL → 检查排除名单 → 截图到缓存目录（`window` 模式约 0.5 s）→ 其他应用上下文 → 计算 dHash 和屏幕缩放比
  - `save()`：把截图按屏幕缩放比缩小到逻辑分辨率后存进数据目录（`--full-res` 不缩小），写 JSON；然后用**原始分辨率**的图做 OCR，把坐标换算到保存的图片上，再写一次 JSON（`add_ocr()`，后台队列也用它）。原图由调用方处理：快捷键的 `capture()` 删掉，daemon 移进 `pending/`。快捷键在 `cloud_blocked()` 时（计量网络等）不做 OCR，用 `ocr_queue.enqueue()` 把原图交给 daemon 的队列（`ocr_queue` 导入了 `capture`，所以在函数里导入）。缩小后再 OCR，kitty 窗口会从 105 行掉到 42 行，所以一定要先用原图识别
- `daemon.py`：每 `--interval` 秒 `take()` 一次；如果和上一次保存的是同一个程序，而且 dHash 相似度（变化最大的格子）≥ `--threshold`，就丢弃，否则 `save(ocr=False)` 后把原图交给 `ocr_queue`。换了程序一定保存；锁屏时跳过（`org.freedesktop.ScreenSaver.GetActive`）。每轮写一行日志，并往 `daemon.jsonl` 追加一条记录，再叫醒 OCR 队列（重新检查锁屏、网络、熔断）。收到 SIGTERM 会先跑完当前这一轮
- `usage.py`：读 `daemon.jsonl`，每一轮算到下一轮为止（最多 2 倍间隔中位数），按 `app` 累加；`locked` 单独列、`excluded` 合成一类（这时 `app` 是排除原因）。`--by detail` 读 keep 那轮的截图 JSON 取浏览器域名 / kitty 前台程序，`similar` 的轮次沿用同一程序上一张
- `ocr_queue.py`：daemon 的后台 OCR 线程。只用云端（`--ocr-timeout` 默认 180 秒），从最新的一张开始；失败就熔断（暂停 1 分钟，每次翻倍，最多 30 分钟；缺 token / 401 / 403 直接 30 分钟并 `notify-send` 一次），NetworkManager `Connectivity` 不是 4 时不试，`--cloud-ocr unmetered`（默认）时计量网络上也不试。不用云端时，只在锁屏（`screen_locked()`，daemon 也用它）且接电源（`/sys/class/power_supply` 的 Mains）时用本地 OCR（4 线程；OpenVINO 2/4/8 线程每张 4.0/3.3/2.5 s、7.1/8.6/11.3 CPU-s），`fallback_reason` 记为 `cloud_blocked()` 的原因；云端只是熔断时，截图要排队超过 1 小时才用本地。识别时每 0.5 s 查一次锁屏，解锁就 kill 子进程（`ocr.Interrupted`），这张留在队列里；队列空闲（`_step()` 返回 False）时也 kill，释放内存。线程是 daemon 线程，停止时直接丢下，没做完的留在 `pending/`，下次启动接着做
- `exclude.py`：排除名单。`take()` 拿到 KWin 状态后、调用 spectacle 之前检查活动窗口（`APPS` 按 `desktop_file`，`CAPTIONS` 按标题子串，`SITES` 按活动标签 URL 的域名，含子域名；标题有歧义时任何一个候选标签命中都算；拿不到 URL 就不排除），命中就抛 `capture.Excluded`；daemon 记为 `skip` / `reason="excluded"`，快捷键弹通知 “Not captured” 后正常退出。Spectacle 自己也在名单里（框选界面是整个桌面的静止画面）
- `similarity.py`：32×32 dHash（schema 15 起；之前是 16×16，长度不同时相似度算 0），分成 4×4 个 8×8 位的格子，相似度 = 1 − 变化最大那一格的不同位数 / 64。整个窗口平均的话，小输入框里多一行字整屏 16×16 hash 仍是 1.000。合成窗口实测：完全相同 1.0，细光标闪烁 0.94–0.97，输入框多一个词或一行 0.84–0.92，终端多一行 0.64，滚动 0.5，内容完全不同 0.4；终端方块光标闪烁 0.89，和打一个词分不出来（kitty 默认 15 秒后停止闪烁）
- `kwin.py`：`get_kwin_state()` 返回活动窗口和各显示器的几何信息。用 jeepney 往 `org.kde.KWin /Scripting` 加载一段临时 KWin 脚本，脚本读 `workspace.activeWindow`、`workspace.screens` 后用 `callDBus` 回调到我们的 unique bus name，用完就 unload（和 kdotool 同一个思路，但一次调用拿全所有字段）
- `apps/browser.py`：Plasma Browser Integration `/TabsRunner`（krunner1 接口）。把窗口标题去掉浏览器后缀，找 `relevance == 1` 且标题完全相同的标签页
- `apps/zotero.py`：Zotero 阅读器里打开的论文。Local API（`localhost:23119/api/users/0`，只读、无需认证，要在 Zotero 设置里允许其他程序通信）没有“当前选中条目 / 当前标签页”的接口，所以解析窗口标题 `标题 - 作者 - 年份 - Zotero`，用 `qmode=titleCreatorYear` 搜索；页码来自数据目录 `~/.local/share/Zotero/storage/<附件 key>/.zotero-reader-state` 的 `pageIndex`（从 0 开始），PDF 是链接文件时也一样。`lrf` 的 `ctrl-o` 用 `zotero://open-pdf/library/items/<附件 key>?page=N` 跳到那一页
- `apps/anki.py`：AnkiConnect（`localhost:8765`）。主窗口在复习时用 `guiReviewActive` + `guiCurrentCard` + `cardsInfo`（取 note id）；窗口标题以 `Browse` 开头时用 `guiSelectedNotes` + `notesInfo`。字段存成纯文本方便搜索；`browse_query`（`cid:` / `nid:`）给 `lrf` 的 `ctrl-o` 用：`guiBrowse` 打开 Browse 窗口，再 `guiSelectCard` 选中。注意 `guiBrowse` 之后选中状态要约 1 秒才生效，立刻调用 `guiSelectedNotes` 会返回空。Browse 窗口已经开着时，Anki 自己的 `activateWindow()` 会被 KWin 的防抢焦点拦下，所以 `lrf --open` 之后再用 `kdotool ... windowactivate` 把它提到前面；没有可打开的内容（旧截图 `anki` 为 null 等）时用 `notify-send` 提示
- `apps/kitty.py`：kitty 远程控制（`kitten @ --to <地址> ls`）。地址从 kitty 子进程的 `/proc/<pid>/environ` 里的 `KITTY_LISTEN_ON` 读（KWin 给的 pid 是 kitty 的）。层级是 kitty → OS window → tab → window（shell，如 zsh）→ `foreground_processes`；前台是 nvim 时，TUI 进程的 `nvim --embed` 子进程才是服务端（它在单独的进程组里，kitty 不会列出来），socket 是 `$XDG_RUNTIME_DIR/nvim.<服务端 pid>.0`，用 `nvim --server … --remote-expr` 一次取回文件、光标、buffer，以及当前 tabpage 每个窗口看得到的原文（`w0`..`w$`，约 10–30 ms）。Lua 代码嵌在 vimscript 的单引号字符串里并合成一行，所以不能有单引号和 `--` 注释；结果用 `vim.json.encode`（非 UTF-8 字节原样透传，Python 端 `errors="replace"`）。插件界面（`buftype` 不是 ''/help/terminal）和 `SECRET_PATTERNS` 匹配的文件不存原文。测试可以用 `uv run python -m linux_recall.apps.kitty <kitty pid>`
- `apps/nvim.py`：kitty 里的 Neovim 和 Neovide 共用。Neovide 的服务端也是 `nvim --embed` 子进程；`lrf` 的 `ctrl-o` 用 `kdotool windowactivate <window.internal_id>` 提起 Neovide 窗口（kdotool 的窗口 id 就是 KWin 的 internal_id）。没有名字的 buffer 直接丢掉
- `apps/obsidian.py`：Obsidian 1.12+ 的官方 CLI（设置 → 通用 → 命令行界面）。窗口标题是 `笔记 - vault - Obsidian 版本`，vault 名传给 `obsidian vault=<名字> eval code=…`，一次调用（约 0.3 s）取回当前文件、模式、光标、标题、tags 和屏幕上看得到的 Markdown 原文：阅读视图取和面板相交的 `previewMode.renderer.sections`（`start.line`/`end.line`），编辑视图用 CodeMirror 的 `posAtCoords` 取上下边缘的行。KWin 的 `resource_class` 是 `md.obsidian.Obsidian`。`code=` 里不能有 `//` 注释和反斜杠（CLI 会把值里的 `\n` 换成换行），所以换行用 `String.fromCharCode(10)`；JS 出错时 CLI 输出 `Error: …` 但退出码仍是 0。`lrf` 的 `ctrl-o` 打开 `obsidian://open?vault=…&file=…`。测试：`uv run python -m linux_recall.apps.obsidian '<窗口标题>'`
- `apps/inkycap.py`：InkyCap（Tauri 写的 Typst 笔记软件）没有 CLI / IPC，窗口标题永远是 `InkyCap`（KWin 的 `resource_class` 是 `inkycap`）。前端每次切到一篇笔记，约 0.5 s 后把它的绝对路径写进 `<notebox>/.inkycap/local.json` 的 `last_active_file`；`~/.config/inkycap/config.json` 列出所有 notebox，每个窗口一个 notebox，所以取 `local.json` 最近修改的那个（多个时 `ambiguous`）。title / date / zid / tags / aliases 直接解析笔记开头的 `#note(...)`，不跑 `typst query`（约 0.8 s CPU）。拿不到滚动位置，所以没有 `lines`；当前标签页不是笔记（collection、mycelial、空标签页）时仍是上一篇。没有能让 InkyCap 打开某个文件的接口，所以没有 `open_link`；`lrf` 的 `ctrl-t` 输出 `path`。测试：`uv run python -m linux_recall.apps.inkycap`
- `apps/okular.py`：Okular 自己的 D-Bus 接口。每个进程是 `org.kde.okular-<pid>`（KWin 给的 pid），每个文档标签页是 `/okular`、`/okular2`…（进程内计数，关掉的标签页留空号，所以从 `/` 的 Introspect 列出来），有 `currentDocument`（本地路径）、`currentPage`（从 1 开始，没文档时 0）、`pages`、`documentMetaData(title/author/mimeType)`。不标记活动标签页，所以按窗口标题 `<标题> — Okular` 匹配：标题是文档 title（有且设置里开了“标题栏显示文档标题”）、文件名或完整路径；改过的文档标题后面有 ` *`。只有一个标签页却对不上时 `match: "only"`。约 2 ms。`lrf` 的 `ctrl-o` 跑 `okular --page N 文件`
- kitty shell integration：`kitten @ ls` 的 `last_reported_cmdline` / `at_prompt` / `last_cmd_exit_status`；命令还在运行时 `last_cmd_output` 是到目前为止的输出，`last_cmd_exit_status` 是上一条命令的（过时的），所以只在 `at_prompt` 时记录。`ls` 里还有 `env`，不要记录
- `apps/claude.py`：`~/.claude/sessions/<pid>.json`（session id、cwd、状态）+ 会话记录 `~/.claude/projects/*/<session id>.jsonl` 末尾 512 KB 里最新的 `ai-title` 和 `last-prompt`（会话记录可以有几十 MB，不要整个读）
- `screenshot.py`：调用 spectacle。`window` 模式是 `-a -S`（`-S` 去掉约 250px 的透明阴影），`fullscreen` 是 `-f`；都加 `--new-instance`，否则快捷键和 daemon 同时截图时，第二次调用会被转发给第一个进程，`--output` 丢失。`window_region()` 把窗口的逻辑坐标换算成整桌面截图的像素：spectacle 用最高的缩放比（2）渲染整个桌面，所以 像素 = (逻辑坐标 − 桌面左上角) × 图宽 / 桌面逻辑宽度
- `ocr.py`：`run_ocr(engines=("cloud", "local"))` 按顺序尝试。云端是 PaddleOCR API。`window` 模式直接上传 spectacle 的原 WebP（有损 VP8，约 0.6 MB；解码再存成 PNG 识别结果完全相同，文件却大 4 倍；JPEG 再压一次会丢 5–60% 的字）；`fullscreen` 模式裁出活动窗口存成 PNG 再上传。`--ocr-timeout`（快捷键默认 60 秒）限制整个云端过程，包括排队重试、每次上传和轮询；轮询每次最多 30 秒，上传不限（`sendall` 整个上传共用一个超时，服务器有时只有约 40 KB/s）。本地 RapidOCR 装了 `openvino` 就用 OpenVINO（CPU；`LOCAL_BACKEND`，记进 `engine`），否则用 ONNX Runtime：同样的 onnx 模型、识别结果完全一样，但 4 线程每张 3.3 s / 8.6 CPU-s，ONNX Runtime 是 5.3 s / 22 CPU-s。试过 OpenVINO 的 GPU（Xe2）：预热后也不比 CPU 快，每个新尺寸都要编译，默认 f16 有约 5% 的行识别结果不同；NPU 要静态形状的模型。它在 `LocalOcr` 这个 spawn 的子进程里跑，图片路径和结果经 `Pipe` 传递（不用 `ProcessPoolExecutor`，因为要能在 `stop()` 为真时 kill，而 `kill_workers()` 要 3.14）。daemon 的队列让同一个子进程连续识别（省掉每张约 0.8 s 的启动、import 和模型编译），每 100 张重启一次；快捷键用一次性的。子进程常驻时内存会涨到约 4–5 GB 后停住（OpenVINO 的缓冲区和 malloc 的空闲内存，不是泄漏）。因为常驻，RapidOCR 的 `Global.max_side_len` 固定为 `MAX_SIDE`（它只缩小不放大，送进去的图不超过 `MAX_SIDE`，所以结果不变）。`local_threads` 限制线程数；`cloud_blocked(policy)` 按 `CLOUD_POLICIES` 和 NetworkManager 的 `Metered`（1 yes / 3 guess-yes）决定能不能用云端；spawn 会重新导入 `__main__`，测试脚本要有 `if __name__ == "__main__"`
- `clicktodo/`（`__init__.py` + `page.html`）：Click to Do。`spectacle -a -S` 原始分辨率截图 → `ocr.cloud_result(..., word_boxes=True)`（只用云端，失败就报错退出）→ 把截图和 OCR 结果写成一个 HTML 页面 → `firefox --new-window`。页面用 pdf.js 的做法：截图上面叠一层透明文字，**每个字符**是一个绝对定位的 `<span>`，用 `scaleX` 拉伸到正好盖住它的框；每行一个 `<div>`，复制时保留换行。`reading_order()` 先把行分成列再排序，否则跨行选择会把侧边栏一起选进来。测试可以用 `firefox --headless --no-remote --profile <临时目录> --screenshot`，页面里加 `show` class 就能看到文字层
- `clicktodo/textfit.py`：把百度的文字重新对齐到截图的像素上，每个字符一个框（百度的行框和文字准，词框不准，见下面的坑）。步骤：
  - 墨迹：行框上面去掉 1/8（上一行的下伸部分），下面保留（`_` 在最底下）；阈值按这一行的对比度自适应（灰字和背景只差约 55，黑字差约 250）
  - 去掉图标：墨迹按“比空格宽得多的空白”分块，和任何词的百度范围都不重叠的块是图标
  - 分词：每个空格取离百度给的位置最近的空白（不能取最宽的空白：全角标点“），”自带的留白比空格还宽）
  - 分字符：词里每段连续墨迹是一个字形，用动态规划 `_align` 分配：一个字符可以占几个字形（中文偏旁），几个字符可以共用一个字形（字母粘连），图标字形可以跳过；代价比较的是相邻字符的间距（百度的绝对位置在行中间会偏一个字符以上，间距却准）。**数量相等也不能直接一一对应**：“机制：Windows”里“制”是两个字形、“ws”粘成一个，数量刚好相等，一一对应会让后面全部错一位
  - 哪一步失败，这一行就保留百度的位置（按 `_advance` 的粗略字宽分给每个字符）
  - 改了这里要跑 `uv run python scripts/check_textfit.py`：用 `~/.cache/linux_recall/clicktodo/` 里保存的百度原始结果（`<id>.ocr.json`）重新对齐，标出可疑的行，再渲染出来看
- `scripts/lrf`：fzf 搜索。每行是一处 OCR 匹配；fzf 调用 `lrf --preview` 生成预览（和 `~/.config/kitty/bin/kitty_fzf_tab.sh` 同一个模式），用 `kitten icat --unicode-placeholder` 在 kitty 里显示高亮后的截图

## 数据格式

每次截图对应一个 JSON 文件，这是原始记录；以后的 SQLite FTS5 索引要能完全从这些 JSON 重建。

- 顶层字段：`schema_version`（当前是 15）、`id`、`captured_at`（带时区的 ISO 8601）、`trigger`（`hotkey` / `timer` / 测试时自定义）、`screenshot`、`screens`、`window`、`browser`、`ocr`
- `screenshot`：`file`、`mode`、保存的 `width`/`height`、`scale`（保存的图片相对原始截图的缩放比）、`captured_width`/`captured_height`、`window_region`（只有 `fullscreen` 模式有）、`dhash`
- `ocr`：`{engine, fallback_reason, elapsed_s, region, text, lines: [{text, score, box: 4 个角点}]}`。`box` 和 `region` 都是**保存下来的那张图片**里的像素坐标。`engine` 是实际用的引擎，`fallback_reason` 是为什么改用本地（云端失败时带上它用了多久），`elapsed_s` 只算给出结果的那个引擎（schema 14 起；之前包含失败的云端）
- 版本变化：2 加了 `screens`，OCR 只识别活动窗口；3 加了 `window_region`、`dhash`；4 默认只截活动窗口，并且缩小保存。旧的截图是整个桌面、没有缩小，搜索和预览脚本要兼容（比如没有 `ocr.region` 时不裁剪）
- 改字段含义时递增 `capture.py` 里的 `SCHEMA_VERSION`
- JSON 分两次原子写入（先写 tmp 再 rename）：第一次 `ocr` 为 `null`；OCR 失败只记日志，截图保留，`ocr` 仍为 `null`，以后可以补跑

## 已踩过的坑

- **KWin 上没有 grim / wlr-screencopy / ext-image-copy-capture**。`org.kde.KWin.ScreenShot2` 只接受 desktop 文件白名单里的调用方，所以借用 spectacle。`spectacle --scaled` 只对 `-f` 有效，`-a` 截图的缩小要自己做
- **TabsRunner 会缓存标签列表**：第一次 `Match` 之后一直用旧数据，直到调用 `Teardown()`。每次查询前后都必须 `Teardown`，否则拿到的是旧标题。它也不标记哪个是活动标签，只能按标题匹配；标题相同的多个标签会标成 `"match": "ambiguous"`。Firefox 隐私窗口直接跳过
- **PaddleOCR 云端 API**（参考 `~/WorkSpace/anki_agent/anki_ocr_paddle.py`）：
  - `optionalPayload` 里加 `"returnWordBox": true`，结果会多出 `text_word`（每行的词）和 `text_word_boxes`（每个词的 `[x0, y0, x1, y1]`）；把一行的词直接拼起来就等于这一行的文字
  - **词框不能直接用**：在 Firefox 窗口上左边缘中位数偏右 7px（最多 11px），“System Settings” 这一行的框整个是错的（System 宽了一倍、从左边的图标开始），shell 提示符里 environment 晚了 12px，导致从 n 开始拖会选到 e。所以要用 `textfit.py` 对齐到像素。修 textfit 时每一步都要在**所有**保存的页面、**所有**行上验证（`scripts/check_textfit.py`），只看出问题的那一行会顾此失彼
  - 检测时默认把最长边缩到 960 px，所以整张三屏桌面（6098 px）只认出 2 行；只上传一个窗口就能认出 100 多行
  - 把 `textDetLimitSideLen` 调大（试过 3938/4000/6098），任务会以 500 失败；服务端 `max_side_limit=4000`，超过 4000 的图先缩小再上传
  - 返回 400 且 `code 10010`（“任务提交队列已满”）表示服务端繁忙，会退避重试；拥堵时任务会在队列里 `pending` 好几分钟，实际处理只要 1–10 秒
  - 怀疑是我们的问题还是服务端的问题时，用 `anki_ocr_paddle.fetch_lines` 跑一张小图对照
- 本地 RapidOCR 默认 `Global.max_side_len=2000`，会把图缩小，所以按图的最长边设置；识别整个三屏桌面要占约 6 个核心、7 秒
- 快捷键：kglobalaccel 在 kwin_wayland 进程里，没法重启；用 D-Bus 的 `doRegister` + `setForeignShortcutKeys` 注册，按键码格式是 Qt 的 `Meta|Alt|key`（例如 `Meta+Alt+R` = `402653266`）
- kitty 图片预览：`kitten icat` 需要真正的 kitty 终端（能报告像素尺寸），在 `script` 伪终端里会报错；要测试就用 `kitty @ launch --type=tab --keep-focus` 开一个后台标签页，测完关掉
- shell 里的 `ls` 是 `eza --git-ignore` 的别名，会隐藏 `.venv/` 等被 gitignore 的文件，查这些目录要用 `/bin/ls`；zsh 里 `$var` 不会按空格拆成多个参数，要用 `${=var}`

## 路线图

1. ✅ 快捷键截图：活动窗口 + 窗口信息 + 浏览器 URL + OCR → JSON
2. ✅ 定时截图 + dHash 去重（daemon），后台 OCR 队列 + 熔断；待做：按活动窗口切换 / idle（`ext-idle-notify-v1`）触发，而不是只靠定时
3. ✅ 命令行搜索（jq、`lrf`）；待做：SQLite FTS5 索引（中文用 jieba 或 simple tokenizer）
4. ✅ Click to Do 第一版（Firefox 页面、按单词选择、复制）；待做：全屏覆盖层（pywebview）、更快的识别
5. 省空间：✅ 只存活动窗口、缩小到逻辑分辨率；待做：旧图片只留 N 天（JSON 永久保留）、降低 WebP 质量
6. 更多应用上下文：✅ Anki（AnkiConnect）、Obsidian（CLI）、kitty（shell 命令和输出、Neovim、Claude Code）、Neovide、Okular（D-Bus）；待做：Dolphin
7. 隐私：✅ 排除名单（密码管理器、认证框、隐私窗口、Spectacle、网站域名）；待做：加密存储、一键暂停；补跑快捷键截图里 `ocr` 为 `null` 的（daemon 的已由 `pending/` 补跑）
