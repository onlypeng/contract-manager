"""Generate a sample contract-template PDF for download.

The sample mirrors the DOCX example: fillable spots are marked with
``{{字段名}}`` markers the system detects and turns into form fields.

Rendering primitives live in :mod:`app.pdf_writer`; this module only lays out
the sample content.
"""
from .pdf_writer import PageBuilder
from . import pdf_render_embedded

PRIMARY = (0.216, 0.188, 0.639)
MUTED = (0.518, 0.573, 0.659)
BODY = (0.09, 0.13, 0.20)
SOFT = (0.278, 0.333, 0.408)


def _content(builder):
    """Compose the sample document body, mirroring the DOCX sample."""
    builder.text("合同模板（示例）", size=22, align="center", color=PRIMARY, space_after=2)
    builder.text("—— 请按实际情况修改并删除本说明 ——", size=9, align="center",
                 color=MUTED, space_after=14)

    builder.text(
        "使用说明：\n"
        "1. 需要填写的位置用双大括号标记，如 {{合同编号}}、{{本公司名称}}，系统会自动识别并生成填写表单。\n"
        "2. 字段名可自定义，但请勿包含大括号；同一字段名多处出现只需填一次。\n"
        "3. 新建合同选择本模板后，填写对应字段即可在线打印或下载填充好的文档。\n"
        "4. 本示例为文字版 PDF，占位符可被识别；扫描件或图片 PDF 无文字层，无法识别。",
        size=10, color=SOFT, space_after=6,
    )
    builder.divider()

    builder.text("合同编号：{{合同编号}}", size=11, color=BODY, space_after=4)
    builder.text("甲方（委托方）：{{本公司名称}}", size=11, color=BODY, space_after=3)
    builder.text("乙方（受托方）：{{相对方名称}}", size=11, color=BODY, space_after=8)
    builder.text(
        "鉴于甲乙双方本着平等、自愿、诚实信用的原则，经友好协商，就相关事宜达成如下协议，"
        "共同遵照执行。",
        size=11, color=BODY, space_after=10,
    )

    builder.text("第一条  合作内容", size=12.5, color=PRIMARY, space_after=4)
    builder.text(
        "1.1 乙方为甲方提供：{{合作内容}}。\n"
        "1.2 服务/交付标准：{{交付标准}}。\n"
        "1.3 合作期限自 {{开始日期}} 起至 {{结束日期}} 止。",
        size=11, color=BODY, space_after=10,
    )

    builder.text("第二条  合同金额与付款", size=12.5, color=PRIMARY, space_after=4)
    builder.text(
        "2.1 合同总金额为人民币（大写）{{合同金额大写}}（¥{{合同金额}}）。\n"
        "2.2 付款方式：{{付款方式}}。\n"
        "2.3 收款账户：开户行 {{本公司开户行}}  账号 {{本公司银行账号}}。",
        size=11, color=BODY, space_after=10,
    )

    builder.text("第三条  双方权利义务", size=12.5, color=PRIMARY, space_after=4)
    builder.text(
        "3.1 甲方应按约定及时支付款项，并提供乙方履约所需的资料与配合。\n"
        "3.2 乙方应按约定的标准与期限完成合作内容，并对履约过程中知悉的甲方信息承担保密义务。",
        size=11, color=BODY, space_after=10,
    )

    builder.text("第四条  违约责任", size=12.5, color=PRIMARY, space_after=4)
    builder.text(
        "任何一方违反本合同约定，应向守约方承担由此造成的直接损失；"
        "具体违约金额或计算方式：{{违约责任}}。",
        size=11, color=BODY, space_after=10,
    )

    builder.text("第五条  争议解决与其他", size=12.5, color=PRIMARY, space_after=4)
    builder.text(
        "5.1 因本合同引起的争议，双方应友好协商；协商不成的，"
        "提交 {{争议管辖地}} 所在地人民法院解决。\n"
        "5.2 本合同一式 {{合同份数}} 份，甲乙双方各执 {{每方份数}} 份，自双方签字盖章之日起生效。",
        size=11, color=BODY, space_after=12,
    )

    builder.divider()
    builder.text("甲方（盖章）：{{甲方盖章}}        乙方（盖章）：{{乙方盖章}}",
                 size=11, color=BODY, space_after=4)
    builder.text("授权代表：{{甲方代表}}            授权代表：{{乙方代表}}",
                 size=11, color=BODY, space_after=4)
    builder.text("签署日期：{{签订日期}}", size=11, color=BODY, space_after=10)
    builder.text(
        "提示：本模板也可改用 PDF 表单域（Acrobat / LibreOffice 添加的文本框、下拉框），"
        "系统同样会自动识别字段名与选项。",
        size=9.5, color=MUTED, space_after=0,
    )
    return builder


def build_sample_pdf():
    """Return the sample PDF template as in-memory bytes.

    Prefer the embedded-font builder so the example itself looks like Word;
    fall back to the legacy writer on minimal installs.
    """
    if pdf_render_embedded.available():
        try:
            return _content(pdf_render_embedded.EmbeddedBuilder()).build()
        except Exception:
            pass
    return _content(PageBuilder()).build()
