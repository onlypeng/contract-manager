/** 处理项目下拉过滤规则的纯函数测试（前端 tagOptions.js）。
 *
 * 规则：处理项目只从合同已勾选的标签中选择；标签本身已随分组裁剪；
 * 已引用的旧项目保留以防编辑时丢值。
 *
 * 运行：node tests/e2e/test_fee_item_filter.mjs
 */
import { feeItemOptions, pruneTagsForGroup } from "../../web/src/tagOptions.js";

let pass = 0;
let fail = 0;
function check(name, cond, detail = "") {
  if (cond) {
    pass += 1;
    console.log(`  [PASS] ${name}`);
  } else {
    fail += 1;
    console.log(`  [FAIL] ${name} :: ${detail}`);
  }
}

const tags = [
  { value: "一般固废", label: "一般固废", group: "环保" },
  { value: "污泥", label: "污泥", group: "环保" },
  { value: "危废", label: "危废", group: "环保" },
  { value: "通用项", label: "通用项", group: "" },
];
const names = (rows) => rows.map((r) => r.value).sort();

// 1. 未勾选任何标签：下拉为空（除已引用项）。
check("未勾选标签时下拉为空", feeItemOptions(tags, [], []).length === 0);

// 2. 勾选多个标签：只显示这些标签。
check("只显示已勾选标签", JSON.stringify(names(feeItemOptions(tags, ["一般固废", "污泥"], []))) === JSON.stringify(["一般固废", "污泥"]));

// 3. 已勾选标签 + 明细中已引用的旧项目：两者都保留（编辑旧合同不丢值）。
check("保留已引用的旧项目", JSON.stringify(names(feeItemOptions(tags, ["一般固废"], [{ item_name: "危废" }]))) === JSON.stringify(["一般固废", "危废"]));

// 4. 分组裁剪：切到别的分组后，非本组合同标签被移除，处理项目随之受限。
const pruned = pruneTagsForGroup(["危废", "通用项"], tags, "其他分组");
check("分组裁剪后仅保留通用标签", JSON.stringify(pruned) === JSON.stringify(["通用项"]));
check("分组裁剪后处理项目只含通用项", JSON.stringify(names(feeItemOptions(tags, pruned, []))) === JSON.stringify(["通用项"]));

// 5. 空输入健壮性。
check("空 tagOptions 不报错", feeItemOptions([], ["x"], []).length === 0);
check("undefined 输入不报错", feeItemOptions(undefined, undefined, undefined).length === 0);

console.log(`\nRESULT: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
