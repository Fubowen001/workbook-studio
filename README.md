# workbook-studio

Excel ↔ Web 自动录入/回填配置平台。用户导入任意业务 Excel 后，为这个工作簿配置目标页面、网页选择器、提交规则和等待规则，再按配置执行导入或导出。每个业务 Excel 会对应一个 `WorkbookProfile`，用于保存页面、字段绑定、工作簿指纹和配置状态。

## 推荐：PySide6 桌面配置器（浏览器常驻）

双击 `start_gui.bat`，或运行：

```powershell
python run_gui.py
```

界面功能：

- **打开 Chrome**：直接启动本机 Chrome，浏览器**一直保持打开**（使用独立配置目录 `state/chrome_profile`，目标网站登录态会保留）
- **项目设置**：站点地址、Excel 路径、默认 sheet、浏览器通道等全部在界面配置；BizWar 的 Game/Team/Period 仅在使用 `part` 兼容路由时需要
- **Excel Sheet 配置**：读取业务 Excel，按 sheet 分页展示所有单元格，可直接在单元格上配置录入/导出
- **页面管理**：每个页面可配置完整 URL、页面 ID、提交模式、提交选择器、等待模式、成功校验；BizWar 兼容模式仍可使用 `part`
- **录入项配置 / 导出项配置**：每个字段都能单独配置网页选择器、字段类型、Excel sheet、Excel cell、数据类型；内部统一保存为 `bindings`
- **配置导入**：可从 Excel 的配置 sheet 导入页面/字段配置，也可导出配置模板
- **任务运行**：导入、导出分开执行；出错后点「重试 / 手动完成 / 跳过」继续

遇到问题时的按钮：

| 按钮 | 含义 |
|------|------|
| 重试 | 重新执行当前页 |
| 继续 | 继续当前页 |
| 手动完成 | 你已在浏览器里手动做完，跳到下一页 |
| 跳过 | 跳过当前页 |
| 退出任务 | 保存进度并停止 |

---

## 命令行（可选）

```powershell
python run.py import --excel "你的Excel路径.xlsx"
python run.py export --excel "你的Excel路径.xlsx"
python run.py status
```

默认使用常驻 Chrome（`state/chrome_profile`），任务结束后浏览器保持打开。

## 1. 安装依赖

```powershell
cd workbook-studio
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
python -m playwright install chromium
```

若公司网络有代理问题：

```powershell
$env:HTTP_PROXY=""
$env:HTTPS_PROXY=""
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

## 2. 配置方式

推荐直接在桌面程序里点击「选择/导入 Excel」。每个 Excel 都会自动生成并使用自己的配置文件，页面配置、录入项、导出项都会自动保存到该 Excel 对应的 profile。

| 文件 | 用途 |
|------|------|
| `config/session.yaml` | 站点地址、Excel 表名、浏览器、路径；BizWar 兼容参数可选 |
| `config/excel_profiles/*.yaml` | 每个 Excel 对应的 `WorkbookProfile` |
| `config/import.yaml` | 旧版 Runner/CLI 兼容配置，保存 profile 时会同步导出 |
| `config/export.yaml` | 旧版 Runner/CLI 兼容配置，保存 profile 时会同步导出 |

`WorkbookProfile` 是当前配置真源，包含：

- `session`：当前业务环境、Excel sheet、浏览器通道。
- `pages`：页面配置，包括 URL、提交/等待/成功校验规则。
- `bindings`：统一的导入/导出字段绑定。
- `workbook`：Excel 文件名、大小、修改时间和 SHA1 指纹。
- `status`：配置校验状态、错误列表和更新时间。

命令行执行 `import` / `export` 时会优先读取对应 Excel 的 `WorkbookProfile`；没有 profile 时才回退到旧版 `config/import.yaml` / `config/export.yaml`。

选择一个新的 Excel 时，程序不会带入任何固定页面。你可以：

- 在「页面管理」里为当前 Excel 新增页面；
- 或者在 Excel 里准备 `页面配置`、`录入配置`、`导出配置` 三张配置 sheet 后导入。

首次使用先复制模板：

```powershell
Copy-Item config/session.example.yaml config/session.yaml
```

然后修改 `config/session.yaml`。通用网站通常只需要 `site.base_url`、Excel 路径和 sheet 名；如果使用 BizWar `part` 兼容路由，再填写 `gameid` / `teamid` / `periodid`：

```yaml
game:
  gameid: "104925"
  teamid: "1044110"
  periodid: "1012592"
```

新版配置支持字段级 sheet/cell，例如：

```yaml
fields:
  - web: "#decision_short_loan"
    sheet: "第1期录入"
    excel: "C3"
    cast: float
```

通用网站建议在页面配置里填写完整 `url`。运行时会优先使用完整 URL，并按页面的 `submit_mode`、`wait_mode`、`success_mode` 执行。需要登录的网站，请先点击「打开 Chrome」并在浏览器中手动登录，后续会复用同一个 Chrome 配置目录。

## 2.1 Excel 配置模板

在 GUI 的「配置导入」页面可点击：

- `导出配置模板 Excel`
- `从 Excel 导入配置`
- `校验配置`

Excel 配置模板包含三张 sheet：

| Sheet | 用途 |
|------|------|
| `页面配置` | 页面名称、页面 ID、part、完整 URL、提交按钮、提交模式、提交选择器、等待模式、等待选择器、成功校验、顺序、启用 |
| `录入配置` | 页面名称、网页选择器、字段类型、Excel sheet、Excel cell、cast、默认值、必填 |
| `导出配置` | 页面名称、网页选择器、字段类型、Excel sheet、Excel cell、cast、默认值、必填 |

页面执行规则：

| 字段 | 推荐值 | 含义 |
|------|--------|------|
| `page_key` | `login` / `order_form` | 任务进度里的稳定页面标识；不填则使用 `part` 或页面名称 |
| `submit_mode` | `selector` / `text` / `none` | 用 CSS/XPath 选择器点击、按按钮文字点击，或不提交 |
| `submit_selector` | `#save` / `//button[...]` | `submit_mode=selector` 时使用 |
| `wait_mode` | `networkidle` / `selector` / `none` / `bizwar_notice` | 提交后的等待方式 |
| `wait_selector` | `.success` | `wait_mode=selector` 时等待该元素出现 |
| `success_mode` | `none` / `selector` / `text` / `bizwar_part` | 成功校验方式 |
| `success_selector` | `.success` / `保存成功` | `success_mode=selector/text` 时使用 |

已生成示例模板：`dataSources/bizwar_config_template.xlsx`。

## 2.2 直接在业务 Excel 上配置

新版 GUI 推荐流程：

1. 点击顶部「选择/导入 Excel」选择业务 Excel。
2. 新 Excel 首次使用时，先到「页面管理」新增该 Excel 对应的网站页面。
3. 打开「Excel Sheet 配置」，程序会按 sheet 分标签展示所有内容。
4. 选中一个单元格，在右侧选择页面、填写网页选择器、字段类型和数据类型。
5. 点击「标记为录入」或「标记为导出」。
6. 被标记的单元格会变色：
   - 蓝色：录入项，Excel → 网页
   - 绿色：导出项，网页 → Excel
   - 黄色：同一个单元格同时配置了录入和导出
7. 需要新增或删除 Excel sheet 时，在该页面点击「新增 Sheet」或「删除当前 Sheet」。
8. 修改单元格内容后，点击「保存 Excel」写回业务表。
9. 页面配置、录入项和导出项都会自动保存到当前 Excel 的独立配置文件。

这种方式适合不同 sheet、不同页面、不同 cell 都不固定的情况，不需要手写 YAML。

## 3. 准备 Excel

你可以直接在「项目设置」里选择自己的 Excel。项目不再默认绑定示例 Excel。

- `录入` sheet：导入时读取
- `回填` sheet：导出时写入

## 4. 登录（首次或登录态过期）

```powershell
python run.py login
```

会打开 Chrome。登录成功后自动保存到 `state/auth.json`。

> 也可跳过此步：运行 `import` / `export` 时若未登录，脚本会等待你在浏览器中登录后继续。

## 5. 导入（Excel → 网页）

```powershell
python run.py import --excel "你的Excel路径.xlsx"
```

常用参数：

| 参数 | 说明 |
|------|------|
| `--dry-run` | 只填写，不提交 |
| `--resume` | 从上次暂停处继续 |
| `--start-index 2` | 从第 3 页（筹资决策）开始 |
| `--pause-before-page` | 每页开始前暂停，等你确认 |
| `--close-browser` | 结束后立即关浏览器 |

## 6. 导出（网页 → Excel）

```powershell
python run.py export --excel "你的Excel路径.xlsx"
```

导出到另一文件：

```powershell
python run.py export --excel "你的Excel路径.xlsx" --out-excel "导出结果.xlsx"
```

## 7. 遇到问题 — 人工介入后继续

页面出现弹框、校验失败等情况时，脚本会：

1. 截图保存到 `artifacts/`
2. 在终端提示你查看浏览器
3. 等待你输入指令：

| 指令 | 含义 |
|------|------|
| `retry` / `r` | 重试当前页面 |
| `continue` / `c` | 继续当前页（不重试已填内容） |
| `done` / `d` | 你已在浏览器手动完成当前页，跳到下一页 |
| `skip` / `s` | 跳过当前页 |
| `quit` / `q` | 保存进度并退出 |

退出后用 `--resume` 继续：

```powershell
python run.py import --excel dataSources/sample_input.xlsx --resume
python run.py export --excel dataSources/sample_input.xlsx --resume
```

查看进度：

```powershell
python run.py status
```

## 8. 修改字段映射

推荐在 GUI 里直接修改字段绑定，或通过 Excel 配置模板导入。保存后会更新对应 Excel 的 `WorkbookProfile`，并同步导出旧版 `config/import.yaml` / `config/export.yaml` 供 Runner/CLI 兼容使用。

扫描 HTML 模板中的字段 ID：

```powershell
python tools/scan_template_fields.py
```

## 9. 期初收付说明

`期初收付` 是确认页：表格只读，导入时直接点击「提交期初收付」。

## 10. 旧版脚本

`run_first4.py` 已弃用，请使用 `run.py import` / `run.py export`。
