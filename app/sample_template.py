"""Generate a sample contract-template DOCX for download.

Fillable spots are marked with ``{{字段名}}`` markers that the system detects
and turns into form fields when a contract is created. Built with the standard
library only — no python-docx dependency.
"""
import io
import zipfile
from xml.sax.saxutils import escape

CONTENT_TYPES = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>'''

RELS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>'''


def _para(text="", *, size=21, bold=False, align=None, space_after=120,
          color=None, italic=False):
    """Build one paragraph; ``text`` may contain newline-separated lines."""
    runs = []
    for i, line in enumerate(text.split("\n")):
        rpr = []
        if bold:
            rpr.append("<w:b/>")
        if italic:
            rpr.append("<w:i/>")
        rpr.append(f'<w:sz w:val="{size}"/>')
        rpr.append(f'<w:szCs w:val="{size}"/>')
        if color:
            rpr.append(f'<w:color w:val="{color}"/>')
        rpr_xml = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
        if i:
            runs.append("<w:r><w:br/></w:r>")
        runs.append(f"<w:r>{rpr_xml}<w:t xml:space='preserve'>{escape(line)}</w:t></w:r>")
    ppr = [f'<w:spacing w:after="{space_after}" w:line="360" w:lineRule="auto"/>']
    if align:
        ppr.append(f'<w:jc w:val="{align}"/>')
    return f"<w:p><w:pPr>{''.join(ppr)}</w:pPr>{''.join(runs)}</w:p>"


def _divider():
    return (
        "<w:p><w:pPr><w:pBdr><w:bottom w:val='single' w:sz='6' "
        "w:space='1' w:color='C7D2FE'/></w:pBdr>"
        '<w:spacing w:after="160"/></w:pPr></w:p>'
    )


def _table_cell(text, width, bold=False):
    """One table cell with a fixed twip width."""
    paragraph = _para(text, size=19, bold=bold, align="center" if bold else None,
                      space_after=0)
    return (
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
        f"{paragraph}</w:tc>"
    )


def _table(rows, widths, header_rows=1):
    """Build a bordered Word table.

    ``rows[header_rows]`` is the repeating prototype row in the sample. It
    carries the ``{{表格:...}}`` marker and per-cell ``{{列:...}}`` markers.
    """
    borders = "".join(
        f'<w:{side} w:val="single" w:sz="6" w:space="0" w:color="C7D2FE"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    table_properties = (
        '<w:tblPr><w:tblW w:w="0" w:type="auto"/>'
        f"<w:tblBorders>{borders}</w:tblBorders>"
        '<w:tblCellMar><w:top w:w="80" w:type="dxa"/>'
        '<w:left w:w="100" w:type="dxa"/>'
        '<w:bottom w:w="80" w:type="dxa"/>'
        '<w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
        "</w:tblPr>"
    )
    grid_items = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    grid = f"<w:tblGrid>{grid_items}</w:tblGrid>"
    trs = []
    for index, row in enumerate(rows):
        cells = "".join(
            _table_cell(text, widths[column], bold=index < header_rows)
            for column, text in enumerate(row)
        )
        trs.append(f"<w:tr>{cells}</w:tr>")
    return f"<w:tbl>{table_properties}{grid}{''.join(trs)}</w:tbl>"


def _document_xml():
    body = []
    body.append(_para("合同模板（示例）", size=36, bold=True, align="center",
                      space_after=60, color="3730A3"))
    body.append(_para("—— 请按实际情况修改并删除本说明 ——", size=18, align="center",
                      space_after=240, color="8492A8", italic=True))

    body.append(_para(
        "使用说明：\n"
        "1. 需要填写的位置用双大括号标记，如 {{合同编号}}、{{本公司名称}}，系统会自动识别并生成填写表单。\n"
        "2. 字段名可自定义，但请勿包含大括号；同一字段名多处出现只需填一次。\n"
        "3. 新建合同选择本模板后，填写对应字段即可在线打印或下载填充好的 Word。\n"
        "4. 重复行用 {{表格:服务明细}} 标记，单元格用 {{列:服务内容}} 等标记，创建合同时可增删行。\n"
        "5. 上传支持 PDF / DOC / DOCX，三种格式都能自动识别字段；PDF 请为文字版。",
        size=19, space_after=200, color="475569",
    ))
    body.append(_divider())

    body.append(_para("合同编号：{{合同编号}}", size=21, bold=True, space_after=160))
    body.append(_para("甲方（委托方）：{{本公司名称}}", size=21, space_after=100))
    body.append(_para("乙方（受托方）：{{相对方名称}}", size=21, space_after=200))
    body.append(_para(
        "鉴于甲乙双方本着平等、自愿、诚实信用的原则，经友好协商，就相关事宜达成如下协议，"
        "共同遵照执行。", size=21, space_after=200,
    ))

    body.append(_para("第一条  合作内容", size=23, bold=True, space_after=120, color="3730A3"))
    body.append(_para(
        "1.1 乙方为甲方提供：{{合作内容}}。\n"
        "1.2 服务/交付标准：{{交付标准}}。\n"
        "1.3 合作期限自 {{开始日期}} 起至 {{结束日期}} 止。",
        size=21, space_after=180,
    ))
    body.append(_para("1.4 服务明细如下（可增减行）：", size=21, space_after=80))
    body.append(_table(
        [
            ["服务内容", "数量", "单价（元）", "小计（元）"],
            ["{{列:服务内容}}{{表格:服务明细}}", "{{列:数量}}",
             "{{列:单价}}", "{{列:小计}}"],
        ],
        widths=[3800, 1000, 1600, 1800],
    ))
    body.append(_para("", size=18, space_after=140))

    body.append(_para("第二条  合同金额与付款", size=23, bold=True, space_after=120, color="3730A3"))
    body.append(_para(
        "2.1 合同总金额为人民币（大写）{{合同金额大写}}（¥{{合同金额}}）。\n"
        "2.2 付款方式：{{付款方式}}。\n"
        "2.3 收款账户：开户行 {{本公司开户行}}  账号 {{本公司银行账号}}。",
        size=21, space_after=180,
    ))

    body.append(_para("第三条  双方权利义务", size=23, bold=True, space_after=120, color="3730A3"))
    body.append(_para(
        "3.1 甲方应按约定及时支付款项，并提供乙方履约所需的资料与配合。\n"
        "3.2 乙方应按约定的标准与期限完成合作内容，并对履约过程中知悉的"
        "甲方信息承担保密义务。",
        size=21, space_after=180,
    ))

    body.append(_para("第四条  违约责任", size=23, bold=True, space_after=120, color="3730A3"))
    body.append(_para(
        "任何一方违反本合同约定，应向守约方承担由此造成的直接损失；"
        "具体违约金额或计算方式：{{违约责任}}。",
        size=21, space_after=180,
    ))

    body.append(_para("第五条  争议解决与其他", size=23, bold=True, space_after=120, color="3730A3"))
    body.append(_para(
        "5.1 因本合同引起的争议，双方应友好协商；协商不成的，"
        "提交 {{争议管辖地}} 所在地人民法院解决。\n"
        "5.2 本合同一式 {{合同份数}} 份，甲乙双方各执 {{每方份数}} 份，自双方签字盖章之日起生效。",
        size=21, space_after=240,
    ))

    body.append(_divider())
    body.append(_para("甲方（盖章）：{{甲方盖章}}      乙方（盖章）：{{乙方盖章}}",
                      size=21, space_after=120))
    body.append(_para("授权代表：{{甲方代表}}          授权代表：{{乙方代表}}",
                      size=21, space_after=120))
    body.append(_para("签署日期：{{签订日期}}",
                      size=21, space_after=120))

    sections = "".join(body)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + sections
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
          '<w:pgMar w:top="1700" w:right="1700" w:bottom="1700" w:left="1700" '
          'w:header="720" w:footer="720" w:gutter="0"/>'
          "</w:sectPr></w:body></w:document>"
    )


def build_sample_docx():
    """Return the sample template as in-memory DOCX bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELS)
        archive.writestr("word/document.xml", _document_xml())
    return buffer.getvalue()
