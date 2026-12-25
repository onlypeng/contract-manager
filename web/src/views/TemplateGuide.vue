<script setup>
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, download } from "../api";
import DataTable from "../components/DataTable.vue";

const downloading = ref("");
const systemVars = ref([]);
const company = ref({});
const engine = ref(null);

const varGroups = computed(() => {
  const groups = [];
  systemVars.value.forEach((item) => {
    let group = groups.find((g) => g.name === item.group);
    if (!group) {
      group = { name: item.group, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  });
  return groups;
});

async function loadSystemVars() {
  try {
    const response = await api.get("/templates/system-vars");
    systemVars.value = response.data.items || [];
    company.value = response.data.company || {};
  } catch (error) {
    systemVars.value = [];
  }
  try {
    const response = await api.get("/templates/pdf-engine");
    engine.value = response.data;
  } catch (error) {
    engine.value = null;
  }
}

const ENGINE_LABELS = {
  libreoffice: "LibreOffice",
  wps: "WPS",
  word: "Microsoft Word",
  builtin: "内置渲染",
};
const samples = [
  {
    key: "docx",
    name: "合同模板示例.docx",
    desc: "推荐格式。填写后保留原始排版，直接生成填充好的 Word。",
    path: "/templates/sample/download",
    filename: "合同模板示例.docx",
  },
  {
    key: "pdf",
    name: "合同模板示例.pdf",
    desc: "文字版 PDF，验证 PDF 占位符识别效果，可对比两种格式。",
    path: "/templates/sample/pdf/download",
    filename: "合同模板示例.pdf",
  },
];

// Vue treats a literal {{name}} in the template as an interpolation and compiles
// it to an undefined variable, rendering an empty string. This helper emits the
// braces as a plain string so the examples actually show up on the page.
const ph = (name) => `{{${name}}}`;
// Same trick for the table example: literal braces in the template source
// would be parsed as a Vue interpolation.
const tableRowExample = "{{列:服务内容}}{{表格:服务明细}}";
const tableColExample = "{{列:数量}}";

const flowSteps = [
  { no: "1", title: "制作模板", desc: "用 Word / WPS 写好条款并标记填写位" },
  { no: "2", title: "上传系统", desc: "在模板管理页上传并选好合同类型" },
  { no: "3", title: "填写字段", desc: "新建合同时选模板，表单自动生成" },
  { no: "4", title: "打印下载", desc: "打印预览或直接下载填充后的 Word" },
];

const formatRows = [
  { item: "支持格式", req: "PDF（.pdf）、Word 文档（.doc / .docx），三种格式均支持字段识别与打印" },
  { item: "文件大小", req: "单个文件不超过 20MB" },
  { item: "内容校验", req: "文件内容必须与扩展名一致（校验文件头）" },
  { item: "DOCX 要求", req: "推荐格式；填写后保留原始排版，支持 {{表格:表格名}} 动态增减表格行" },
  { item: "PDF 要求", req: "文字版 PDF 可识别占位符；也支持带表单域（AcroForm）的 PDF，扫描件无法识别" },
  { item: "DOC 要求", req: "支持 Word 97-2003（.doc）文字版；填写后下载为 .docx" },
  { item: "排版建议", req: "A4 纸张，正文小四/五号字，条款编号清晰" },
];

// Mirrors infer_kind() in app/template_fields.py so the guide stays truthful.
const kindRows = [
  { keywords: "日期、时间，或以「日」结尾", kind: "日期选择器", example: "验收日期、交付日" },
  { keywords: "金额、价款、费用、价格、数量、份数、天数", kind: "数字输入框", example: "合同金额、服务份数" },
  { keywords: "内容、标准、描述、说明、备注、条款、范围、方式", kind: "多行文本域", example: "服务内容、验收标准" },
  { keywords: "其余字段名", kind: "单行文本框", example: "相对方名称、合同编号" },
  { keywords: "PDF 下拉表单域（选项自动读取）", kind: "下拉选择框", example: "付款方式、币种" },
];

const tableSteps = [
  "在 Word 表格中先做好表头和一行示例数据行。",
  "在需要重复的这一行任意单元格写入 {{表格:表格名}}，例如 {{表格:服务明细}}。",
  "该行每个单元格用 {{列:列名}} 标记，例如 {{列:服务内容}}、{{列:数量}}；也可直接写 {{服务内容}}。",
  "上传后，模板管理页「字段」会显示「动态表格」及其列；创建合同时可逐行增删填写。",
];

const acroSteps = [
  {
    tool: "LibreOffice Draw（免费）",
    steps: [
      "用 Draw 打开 PDF，在顶部工具栏切换到「表单」控件组。",
      "添加「文本框」或「下拉框」，拖到需要填写的位置。",
      "双击控件打开属性，设置「字段名称」——它会成为填写表单里的字段名。",
      "下拉框在属性里填入选项；保存时选择 PDF 格式即可。",
    ],
  },
  {
    tool: "Adobe Acrobat",
    steps: [
      "打开 PDF，在右侧工具中找到「准备表单」（Prepare Form）。",
      "在需要的位置添加文本域或下拉列表，调整大小。",
      "为每个域设置有意义的名称，下拉域在「选项」里填写条目。",
      "保存文件后上传，模板管理页点「字段」可确认识别结果。",
    ],
  },
];

const faqItems = [
  {
    q: "点「字段」看不到任何字段？",
    a: "常见原因：模板里没有写 {{占位符}}；PDF 是扫描件（无文字层）；或 PDF 表单域没有添加成功。可先在模板管理页点「字段」查看识别结果，再对照本页检查写法。",
  },
  {
    q: "占位符在 Word 里被拆开了怎么办？",
    a: "尽量一次性输入完整的双大括号标记，中途不要切换字体或分段粘贴。如果识别不到，删除后重新输入整个标记再保存。",
  },
  {
    q: "下载的 Word 和原 PDF 排版不一样？",
    a: "DOCX 模板会保留原始排版；PDF / DOC 模板是按识别出的文字重建的干净 DOCX，图片、表格线和复杂版式无法保留。需要完整版式请优先用 DOCX 模板。",
  },
  {
    q: "PDF 表单域填的内容去哪了？",
    a: "表单域的值不会写回原 PDF，而是显示在打印预览与下载 DOCX 末尾的「表单填写内容」区。这样也避免了 PDF 字体不支持中文导致的乱码。",
  },
  {
    q: "同一个字段出现多次要填几遍？",
    a: "只需填一次，模板中所有同名标记会一起替换。",
  },
  {
    q: "合同类型应该怎么选？",
    a: "合同类型来自系统数据字典，需与模板内容一致。选错会导致新建合同时在选择模板的下拉框里找不到它。",
  },
  {
    q: "模板里的表格能自动增加行吗？",
    a: "DOCX 模板可以：在重复行写 {{表格:表格名}}，单元格写 {{列:列名}}。创建合同时会出现可增删行的表格编辑器；DOC/PDF 模板只能保留静态表格，不能自动增删行。",
  },
];

onMounted(loadSystemVars);

async function fetchSample(sample) {
  downloading.value = sample.key;
  try {
    await download(sample.path, sample.filename);
    ElMessage.success(`${sample.name} 已开始下载`);
  } catch (error) {
    ElMessage.error(error.message || "下载失败");
  } finally {
    downloading.value = "";
  }
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">模板制作说明</div>
        <div class="page-heading-sub">了解模板变量、表格字段与金额中文大写写法</div>
      </div>
      <div class="page-actions">
        <el-button @click="$router.push('/templates')"><el-icon><Back /></el-icon>返回模板管理</el-button>
        <el-button type="primary" :loading="downloading === 'docx'" @click="fetchSample(samples[0])">
          <el-icon><Download /></el-icon>下载示例模板
        </el-button>
      </div>
    </div>

    <div class="flow-strip">
      <div v-for="step in flowSteps" :key="step.no" class="flow-step">
        <div class="flow-no">{{ step.no }}</div>
        <div class="flow-text">
          <div class="flow-title">{{ step.title }}</div>
          <div class="flow-desc">{{ step.desc }}</div>
        </div>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      :title="`模板用途：在模板中用 ${ph('字段名')} 标记填写位置，用 ${ph('表格:服务明细')} + ${ph('列:服务内容')} 标记可增减行的表格。上传后自动生成填写表单，新建合同即可填写、在线打印或下载填充好的 Word。`"
      style="margin-bottom: 14px"
    />

    <el-row :gutter="14">
      <el-col :xs="24" :lg="14">
        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><Document /></el-icon>一、文件格式要求</span></div>
          <div class="panel-body guide-body">
            <DataTable :auto-height="false" :paginated="false" :data="formatRows" size="small" border>
              <el-table-column prop="item" label="项目" width="100" />
              <el-table-column prop="req" label="要求" />
            </DataTable>
            <div class="note-box">
              <strong>注意：</strong>上传时会校验文件内容与扩展名是否一致。把 .exe 伪装成 .pdf 上传会被拒绝。
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><List /></el-icon>二、推荐的模板结构</span></div>
          <div class="panel-body guide-body">
            <p class="lead">一份规范模板建议包含以下部分，顺序清晰、条款完整：</p>
            <ol class="guide-list">
              <li><strong>标题与编号位</strong>：合同名称、合同编号空白处。</li>
              <li><strong>双方主体信息</strong>：名称、统一社会信用代码、地址、联系人。</li>
              <li><strong>鉴于条款</strong>：说明签约背景与目的。</li>
              <li><strong>正文条款</strong>：合作内容、金额与付款、期限、权利义务、违约责任、争议解决等，逐条编号。</li>
              <li><strong>签署区</strong>：双方盖章、授权代表签字、签署日期。</li>
            </ol>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><EditPen /></el-icon>三、占位符与命名规范（重要）</span></div>
          <div class="panel-body guide-body">
            <p class="lead">需要填写的位置用<strong>双大括号</strong>包住字段名，例如 <code>{{ ph("服务内容") }}</code>。系统会自动识别所有占位符，在新建合同页生成对应的填写表单。第七节的「系统固定变量」由程序自动填充，无需填写。</p>
            <ul class="guide-list">
              <li>格式：<code>{{ ph("字段名") }}</code>，如 <code>{{ ph("服务内容") }}</code>、<code>{{ ph("付款方式") }}</code>、<code>{{ ph("违约责任") }}</code>。</li>
              <li>同一字段名在模板中出现多处，<strong>只需填一次</strong>，所有位置会一起替换。</li>
              <li>字段名里<strong>不要包含大括号</strong>，可含中文、字母、数字和空格；建议简洁且见名知意。</li>
              <li>可在模板管理页点「字段」，勾选哪些字段是<strong>必填</strong>；创建合同时未填必填项会被直接拦截。与合同信息同名的字段（如 {{ ph("合同金额") }}）由合同信息自动满足，无需重复填。</li>
              <li>合同保存时会把模板生成正文归档为「正文草稿」；审批全部通过后该正文<strong>定为一个版本</strong>（已定版），之后再次生成会产生新版本。</li>
              <li>填写后点「打印合同」打开打印预览（浏览器打印为 PDF/纸质），或点「下载已填写 Word」保存填充内容后的 DOCX 文件。</li>
              <li><strong>DOCX / DOC / PDF</strong> 三种格式都支持文本占位符；PDF 需为文字版（可复制文字），扫描件无法识别。</li>
              <li>PDF / DOC 模板下载的是按识别文本重建的 DOCX（不含原 PDF 图片/复杂排版），DOCX 模板则保留原始排版。</li>
              <li>上传时选择对应的<strong>适用合同类型</strong>，该类型来自系统数据字典；类型选错会导致新建合同时找不到模板。</li>
            </ul>
            <div class="note-box">
              提示：可在模板管理页点某条模板的「字段」查看已识别的占位符与表单域清单；下载本页示例模板可看到完整的占位符写法。
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><Grid /></el-icon>四、字段名与控件类型对照</span></div>
          <div class="panel-body guide-body">
            <p class="lead">系统会根据字段名里的关键字自动选择合适的输入控件，按下面的习惯命名即可：</p>
            <DataTable :auto-height="false" :paginated="false" :data="kindRows" size="small" border>
              <el-table-column prop="keywords" label="字段名包含" />
              <el-table-column prop="kind" label="生成控件" width="120" />
              <el-table-column prop="example" label="示例" />
            </DataTable>
            <div class="note-box">
              例如字段名叫「验收日期」会出现日期选择器，叫「合同份数」会出现数字框；想用多行输入就把字段名叫「服务内容」。PDF 下拉表单域的选项会自动读取，无需遵守以上命名规则。
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><Grid /></el-icon>五、动态表格（DOCX）</span></div>
          <div class="panel-body guide-body">
            <p class="lead">服务清单、付款计划等需要按实际情况增减行的表格，用「标记行」的方式实现：</p>
            <ol class="guide-list">
              <li v-for="(step, index) in tableSteps" :key="index">{{ step }}</li>
            </ol>
            <div class="code-card">
              <div>表头：服务内容 | 数量 | 单价</div>
              <div>标记行：{{ tableRowExample }} | {{ tableColExample }} | {{ ph("列:单价") }}</div>
            </div>
            <div class="note-box">
              标记行本身是排版样板，不会出现在最终合同里；渲染时会按填写的行数复制它，保留列宽、边框和字体。动态表格目前仅 DOCX 模板支持；DOC / PDF 模板中的静态表格仍会按原样保留。
            </div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><span class="panel-title"><el-icon><Files /></el-icon>六、PDF 表单域制作（可选）</span></div>
          <div class="panel-body guide-body">
            <p class="lead">除了写 <code>{{ ph("字段名") }}</code>，PDF 模板也可以直接用可填写表单域，字段名和下拉选项会自动识别：</p>
            <div v-for="group in acroSteps" :key="group.tool" class="acro-group">
              <div class="acro-tool">{{ group.tool }}</div>
              <ol class="guide-list">
                <li v-for="(step, index) in group.steps" :key="index">{{ step }}</li>
              </ol>
            </div>
            <div class="note-box">
              表单域的名称建议用中文且见名知意；签名字段不会被识别。填写后内容显示在打印预览与下载 DOCX 末尾的「表单填写内容」区，不会写回原 PDF。
            </div>
          </div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="10">
        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><Download /></el-icon>七、下载示例模板</span></div>
          <div class="panel-body guide-body">
            <div v-for="sample in samples" :key="sample.key" class="sample-card">
              <div class="sample-icon"><el-icon><Document /></el-icon></div>
              <div class="sample-info">
                <div class="sample-name">{{ sample.name }}</div>
                <div class="sample-desc">{{ sample.desc }}</div>
              </div>
              <el-button
                size="small"
                :loading="downloading === sample.key"
                @click="fetchSample(sample)"
              >
                下载
              </el-button>
            </div>
            <div class="note-box" style="margin-top: 12px">
              DOCX 示例含普通填写变量、系统自动变量（其中 {{ ph("合同金额大写") }} 会根据填写的合同金额自动生成中文大写）和 1 张动态表格（服务明细）；PDF 示例为同版式的纯文本字段版，不支持动态表格。下载后按第二节的结构增删条款，上传后用「字段」核对识别结果。
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Connection /></el-icon>八、系统固定变量（自动填充）</span>
          </div>
          <div class="panel-body guide-body">
            <p class="lead">
              下列变量由程序自动填充，模板里照写即可，创建合同时无需手工填写；当前公司名称：<strong>{{ company.company_name || "未配置" }}</strong>
            </p>
            <div v-for="group in varGroups" :key="group.name" class="var-group">
              <div class="var-group-name">{{ group.name }}</div>
              <DataTable :auto-height="false" :paginated="false" :data="group.items" size="small" border>
                <el-table-column label="变量名" min-width="150">
                  <template #default="{ row }">
                    <code>{{ ph(row.name) }}</code>
                  </template>
                </el-table-column>
                <el-table-column prop="label" label="取值来源" width="120" />
              </DataTable>
            </div>
            <div class="note-box">
              本公司信息在「公司信息」维护；相对方信息在「相对方管理」维护。选择相对方后，相对方变量自动带出；日期、金额等变量绑定上方合同信息。
            </div>
            <div v-if="engine" class="engine-note">
              <div>
                正文 PDF 转换引擎：<strong>{{ ENGINE_LABELS[engine.active] || engine.active }}</strong>
                <span class="tool-hint">（{{ engine.platform }} · 配置 {{ engine.configured }}）</span>
              </div>
              <div v-if="engine.warning" class="engine-warn">{{ engine.warning }}</div>
              <div v-else-if="engine.cjk_fonts === false" class="engine-warn">
                未检测到中文字体，转换出的 PDF 可能显示为方块，请安装 fonts-noto-cjk。
              </div>
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><UploadFilled /></el-icon>九、上传步骤</span></div>
          <div class="panel-body guide-body">
            <ol class="guide-list">
              <li>左侧菜单进入「模板管理」，点右上角「上传模板」。</li>
              <li>选择文件后，<strong>模板名称自动取文件名</strong>（可改）；合同类型默认沿用左侧当前的类型筛选。</li>
              <li>上传成功后<strong>自动打开字段清单</strong>，核对识别结果并勾选必填项，一次保存即可。</li>
              <li>可直接点弹窗里的「用此模板新建合同」开始起草，无需再回列表查找。</li>
              <li>之后可随时编辑名称、替换文件或停用；停用后不再出现在新建合同的下拉框中。</li>
            </ol>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><span class="panel-title"><el-icon><QuestionFilled /></el-icon>十、常见问题</span></div>
          <div class="panel-body guide-body">
            <div v-for="(item, index) in faqItems" :key="index" class="faq-item">
              <div class="faq-q">{{ index + 1 }}. {{ item.q }}</div>
              <div class="faq-a">{{ item.a }}</div>
            </div>
          </div>
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.guide-body { font-size: 13.5px; color: var(--app-ink-soft); }
.guide-body .lead { margin: 0 0 10px; }
.guide-list { margin: 0; padding-left: 20px; }
.guide-list li { margin-bottom: 8px; line-height: 1.7; }
.guide-list li:last-child { margin-bottom: 0; }
.guide-body code {
  background: var(--app-primary-soft, #eef2ff);
  color: var(--app-primary, #4f46e5);
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 12.5px;
}
.note-box {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--app-warn-bg);
  border: 1px solid var(--app-warn-line);
  color: var(--app-warn-ink);
  font-size: 12.5px;
  line-height: 1.7;
}
.code-card {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  background: var(--app-code-bg, #f8f9ff);
  color: var(--app-ink);
  font-size: 12.5px;
  line-height: 1.9;
  word-break: break-all;
}
.sample-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border: 1px solid var(--app-line);
  border-radius: 10px;
  background: var(--app-surface, #fff);
}
.sample-card + .sample-card { margin-top: 10px; }
.sample-card .el-button { flex: 0 0 auto; margin-left: auto; }
.sample-icon {
  flex: 0 0 44px;
  height: 44px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: var(--app-primary-soft, #eef2ff);
  color: var(--app-primary, #4f46e5);
  font-size: 22px;
}
.sample-info { min-width: 0; }
.sample-name { font-weight: 700; color: var(--app-ink); }
.sample-desc { font-size: 12px; color: var(--app-muted); margin-top: 2px; line-height: 1.5; }
.flow-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.flow-step {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--app-line);
  border-radius: 10px;
  background: var(--app-surface, #fff);
}
.flow-no {
  flex: 0 0 26px;
  height: 26px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--app-primary-soft, #eef2ff);
  color: var(--app-primary, #4f46e5);
  font-size: 13px;
  font-weight: 700;
}
.flow-text { min-width: 0; }
.flow-title { font-size: 13px; font-weight: 700; color: var(--app-ink); }
.flow-desc { font-size: 11.5px; color: var(--app-muted); margin-top: 2px; line-height: 1.5; }
.acro-group { margin-bottom: 14px; }
.acro-group:last-of-type { margin-bottom: 0; }
.acro-tool { font-weight: 700; color: var(--app-ink); margin-bottom: 6px; }
.engine-note {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  background: var(--app-surface, #fff);
  font-size: 12.5px;
  color: var(--app-ink-soft);
  line-height: 1.7;
}
.engine-warn { color: var(--app-warn-ink); margin-top: 2px; }
.var-group { margin-bottom: 12px; }
.var-group:last-of-type { margin-bottom: 0; }
.var-group-name { font-weight: 700; color: var(--app-ink); margin-bottom: 6px; }
.faq-item { padding: 9px 0; border-bottom: 1px solid var(--app-line-soft); }
.faq-item:last-child { border-bottom: 0; padding-bottom: 0; }
.faq-item:first-child { padding-top: 0; }
.faq-q { font-weight: 700; color: var(--app-ink); line-height: 1.6; }
.faq-a { color: var(--app-ink-soft); line-height: 1.7; margin-top: 4px; }
@media (max-width: 900px) {
  .flow-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 520px) {
  .flow-strip { grid-template-columns: 1fr; }
}
</style>
