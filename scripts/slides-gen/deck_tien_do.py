"""Slide báo cáo tiến độ nhóm InfoSeek (N1), IT4863 Tìm kiếm thông tin, 08/12/2026.
Chạy: python3 scripts/slides-gen/deck_tien_do.py [đường_dẫn_ra.pptx] [template.pptx]
Mặc định ghi ra slides/InfoSeek_N1_BaoCaoTienDo_08-12.pptx.

Cần: pip install python-pptx lxml.
- Có template "HUST - RED PPT TEMPLATE 2026 - 4x3.pptx" (cùng thư mục với script): dùng layout dải đỏ của template,
  giữ slide tiêu đề (slide 3) và slide cảm ơn (slide 13) của template.
- Không có template: tự vẽ dải tiêu đề đỏ, vạch cam, chân trang và slide bìa đỏ (khổ 4:3).
"""
import sys
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1] / "slides" / "InfoSeek_N1_BaoCaoTienDo_08-12.pptx"
TEMPLATE_NAME = "HUST - RED PPT TEMPLATE 2026 - 4x3.pptx"
TEMPLATE = Path(sys.argv[2]) if len(sys.argv) > 2 else next(
    (p for p in (HERE / TEMPLATE_NAME, HERE.parent / TEMPLATE_NAME) if p.exists()), HERE / TEMPLATE_NAME)
USE_TEMPLATE = TEMPLATE.exists()

RED = RGBColor(0xC0, 0x00, 0x00)
DARK = RGBColor(0x26, 0x26, 0x26)
GREY = RGBColor(0x59, 0x59, 0x59)
MUTED = RGBColor(0x80, 0x80, 0x80)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
TINT = RGBColor(0xFB, 0xEC, 0xEC)
PANEL = RGBColor(0xF3, 0xF3, 0xF3)
ORANGE = RGBColor(0xE5, 0x9F, 0x0D)
GREEN = RGBColor(0x2E, 0x7D, 0x32)
LIGHT = RGBColor(0xD9, 0xD9, 0xD9)
FONT = "Calibri"

GROUP = "Nhóm InfoSeek (N1)"
COURSE = "IT4863 · Tìm kiếm thông tin"
DATE = "08/12/2026"

# ---------------------------------------------------------------- khung trình bày
if USE_TEMPLATE:
    prs = Presentation(str(TEMPLATE))
    L_CONTENT = prs.slide_layouts[3]     # dải đỏ tiêu đề + vạch cam + logo chân trang
    sldIdLst = prs.slides._sldIdLst
    for k, sid in enumerate(list(sldIdLst)):
        if k not in (2, 12):
            prs.part.drop_rel(sid.rId)
            sldIdLst.remove(sid)
    title_slide, thanks_slide = prs.slides[0], prs.slides[1]
    for k, sl in enumerate((title_slide, thanks_slide), 1):
        sl.part.partname = PackURI(f"/ppt/slides/slide{900 + k}.xml")
    thanks_id = list(sldIdLst)[1]
    sldIdLst.remove(thanks_id)
    # vùng nội dung của layout: 0.97 – 6.7 in
    Y0, Y1 = 0.97, 6.7
else:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(7.5)
    L_CONTENT = prs.slide_layouts[6]     # trống
    Y0, Y1 = 0.92, 6.95

# Tọa độ viết theo khung 0.78–6.95 in, co giãn vào vùng nội dung [Y0, Y1].
XF = [False]
K = (Y1 - Y0) / (6.95 - 0.78)


def _y(y):
    return Y0 + (y - 0.78) * K if XF[0] else y


def _h(h):
    return h * K if XF[0] else h


# ---------------------------------------------------------------- tiện ích
def set_run(run, size, bold=False, color=DARK, italic=False):
    f = run.font
    f.name, f.size, f.bold, f.italic = FONT, Pt(size), bold, italic
    f.color.rgb = color


def bulletize(p, indent=0.2, char="•"):
    pPr = p._p.get_or_add_pPr()
    pPr.set("marL", str(int(Inches(indent))))
    pPr.set("indent", str(-int(Inches(indent))))
    etree.SubElement(pPr, qn("a:buChar")).set("char", char)


def text(slide, x, y, w, h, paras, anchor=MSO_ANCHOR.TOP, name=None, space_after=4):
    tb = slide.shapes.add_textbox(Inches(x), Inches(_y(y)), Inches(w), Inches(_h(h)))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    for i, d in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = d.get("align", PP_ALIGN.LEFT)
        p.space_after = Pt(d.get("space_after", space_after))
        for t, opt in d.get("runs") or [(d["text"], {})]:
            r = p.add_run()
            r.text = t
            set_run(r, opt.get("size", d.get("size", 15)), opt.get("bold", d.get("bold", False)),
                    opt.get("color", d.get("color", DARK)), opt.get("italic", d.get("italic", False)))
        if d.get("bullet"):
            bulletize(p)
    return tb


def box(slide, x, y, w, h, fill=PANEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, name=None, radius=0.06, line=None):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(_y(y)), Inches(w), Inches(_h(h)))
    if name:
        s.name = name
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(1.25)
    s.shadow.inherit = False
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    return s


def arrow(slide, x1, y1, x2, y2, color=GREY, width=1.75):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(_y(y1)), Inches(x2), Inches(_y(y2)))
    c.line.color.rgb = color
    c.line.width = Pt(width)
    etree.SubElement(c.line._get_or_add_ln(), qn("a:tailEnd")).set("type", "triangle")
    return c


def table(slide, x, y, w, col_w, rows, size=12, row_h=0.34, hl_rows=(), name=None, left_cols=(0,),
          bold_cells=(), color_cells=None):
    row_h = _h(row_h)
    shp = slide.shapes.add_table(len(rows), len(rows[0]), Inches(x), Inches(_y(y)), Inches(w), Inches(row_h * len(rows)))
    if name:
        shp.name = name
    tbl = shp.table
    for attr in ("bandRow", "firstRow"):
        tbl._tbl.tblPr.set(attr, "0")
    for j, cw in enumerate(col_w):
        tbl.columns[j].width = Inches(cw)
    for i, row in enumerate(rows):
        tbl.rows[i].height = Inches(row_h)
        for j, val in enumerate(row):
            cell = tbl.cell(i, j)
            cell.margin_left = cell.margin_right = Inches(0.07)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = RED if i == 0 else TINT if i in hl_rows else (WHITE if i % 2 else PANEL)
            cell.text_frame.word_wrap = True
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if j in left_cols else PP_ALIGN.CENTER
            r = p.add_run()
            r.text = str(val)
            col = WHITE if i == 0 else (color_cells or {}).get((i, j), DARK)
            set_run(r, size, i == 0 or i in hl_rows or (i, j) in bold_cells, col)
    return shp


def takeaway(slide, x, y, w, h, items, size=14, name="Điểm chính"):
    box(slide, x, y, w, h, fill=TINT, name=name)
    paras = [dict(runs=it if isinstance(it, list) else [(it, {})], size=size, bullet=True, space_after=4) for it in items]
    text(slide, x + 0.18, y + 0.1, w - 0.36, h - 0.2, paras, anchor=MSO_ANCHOR.MIDDLE, name=name + " (chữ)")


def stat_card(slide, x, y, w, h, big, small, big_size=24, fill=PANEL, name=None, small_size=12):
    box(slide, x, y, w, h, fill=fill, name=name)
    text(slide, x + 0.12, y + 0.06, w - 0.24, h - 0.12,
         [dict(text=big, size=big_size, bold=True, color=RED, space_after=1, align=PP_ALIGN.CENTER),
          dict(text=small, size=small_size, color=DARK, align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)


def card(slide, x, y, w, h, head, lines, fill=PANEL, size=14, head_size=16, line=None, name=None):
    box(slide, x, y, w, h, fill=fill, line=line, name=name)
    paras = [dict(text=head, size=head_size, bold=True, color=RED, space_after=4)]
    for ln in lines:
        paras.append(dict(runs=ln if isinstance(ln, list) else [(ln, {})], size=size, bullet=True, space_after=3))
    text(slide, x + 0.15, y + 0.12, w - 0.3, h - 0.2, paras, name=(name or head) + " (chữ)")


def B(t, **kw):
    return (t, dict(bold=True, **kw))


def N(t, **kw):
    return (t, dict(**kw))


def add_slide_number(slide, layout):
    for sp in layout.placeholders:
        if "SLIDE_NUMBER" in str(sp.placeholder_format.type):
            slide.shapes._spTree.append(__import__("copy").deepcopy(sp._element))
            return


N_SLIDE = [1]


def content(title, tag, question=None, notes=""):
    """Slide nội dung: tiêu đề trên dải đỏ, nhãn phần ở góc phải."""
    XF[0] = False
    s = prs.slides.add_slide(L_CONTENT)
    N_SLIDE[0] += 1
    if USE_TEMPLATE:
        t = s.shapes.title
        t.left, t.top, t.width, t.height = Inches(0.26), Inches(0.09), Inches(6.95), Inches(0.49)
        r = t.text_frame.paragraphs[0].add_run()
        r.text = title
        r.font.name, r.font.size = FONT, Pt(22)
        for ph in list(s.placeholders):
            if ph.placeholder_format.idx != 0:
                ph._element.getparent().remove(ph._element)
        add_slide_number(s, L_CONTENT)
    else:
        box(s, 0, 0, 10, 0.68, fill=RED, shape=MSO_SHAPE.RECTANGLE, name="Dải tiêu đề")
        box(s, 0, 0.68, 10, 0.06, fill=ORANGE, shape=MSO_SHAPE.RECTANGLE, name="Vạch cam")
        text(s, 0.3, 0.09, 7.0, 0.5, [dict(text=title, size=22, bold=True, color=WHITE)],
             anchor=MSO_ANCHOR.MIDDLE, name="Tiêu đề")
        box(s, 0.3, 7.08, 9.4, 0.015, fill=LIGHT, shape=MSO_SHAPE.RECTANGLE, name="Đường chân trang")
        text(s, 0.3, 7.13, 7.0, 0.25, [dict(text=f"{COURSE} · {GROUP} · Báo cáo tiến độ {DATE}", size=9.5,
                                            color=MUTED)], name="Chân trang")
        text(s, 8.7, 7.13, 1.0, 0.25, [dict(text=str(N_SLIDE[0]), size=9.5, color=MUTED, align=PP_ALIGN.RIGHT)],
             name="Số slide")
    text(s, 7.1, 0.09, 2.65, 0.49, [dict(text=tag, size=10.5, bold=True, color=WHITE, align=PP_ALIGN.RIGHT)],
         anchor=MSO_ANCHOR.MIDDLE, name="Nhãn phần")
    XF[0] = True
    if question:
        text(s, 0.5, 0.8, 9.0, 0.3, [dict(text=question, size=13, italic=True, color=GREY)], name="Câu hỏi")
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


TAG = {1: "1 · TỔNG QUAN", 2: "2 · BÁO CÁO 23/11", 3: "3 · THU THẬP", 4: "4 · TÌM KIẾM",
       5: "5 · DASHBOARD", 6: "6 · THAY ĐỔI 07–08/12", 7: "7 · KẾ HOẠCH"}

MEMBERS = ["Nguyễn Ngọc Tuấn · 20262434M", "Đỗ Tiến Dương · 20262449M", "Lattana Aphixay · 20262696M",
           "Nguyễn Tiến Luyện · 20262090M", "Chung Hoàng Minh · 20262231M"]

# ================================================================ 1. Bìa
COVER_TITLE = ["Báo cáo tiến độ", "Hệ thống tìm kiếm Infoseek", "trên hust.edu.vn"]
COVER_SUB = [(f"{COURSE} · {GROUP}", 16, True), ("So với báo cáo 23/11 và các thay đổi đến " + DATE, 14, False),
             ("Thành viên: " + "; ".join(m.split(" · ")[0] for m in MEMBERS), 12, False),
             ("Hà Nội, tháng 12 năm 2026", 13, False)]
COVER_NOTES = ("[≈ 30 giây] Kính thưa thầy, nhóm InfoSeek xin báo cáo tiến độ đề tài: hệ thống thu thập và tìm kiếm "
               "trên hust.edu.vn. Nhóm sẽ nhắc lại nội dung báo cáo ngày 23/11, những gì đã làm từ đó tới nay, các thay "
               "đổi ngày 07–08/12 và việc còn lại.")
if USE_TEMPLATE:
    XF[0] = False
    t_title, t_sub = [sh for sh in title_slide.shapes if sh.has_text_frame][:2]
    t_title.left, t_title.top, t_title.width, t_title.height = Inches(0.45), Inches(1.75), Inches(6.9), Inches(1.9)
    tf = t_title.text_frame
    tf.clear()
    tf.word_wrap = True
    for i, line in enumerate(COVER_TITLE):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        r = p.add_run()
        r.text = line
        set_run(r, 30, True, RED)
    t_sub.left, t_sub.top, t_sub.width, t_sub.height = Inches(0.45), Inches(3.95), Inches(6.6), Inches(2.6)
    tf = t_sub.text_frame
    tf.clear()
    tf.word_wrap = True
    for i, (t, sz, b) in enumerate(COVER_SUB):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(6)
        r = p.add_run()
        r.text = t
        set_run(r, sz, b, RED if i == 0 else DARK if i < 3 else GREY)
    title_slide.notes_slide.notes_text_frame.text = COVER_NOTES
else:
    s = prs.slides.add_slide(L_CONTENT)
    box(s, 0, 0, 10, 7.5, fill=RED, shape=MSO_SHAPE.RECTANGLE, name="Nền bìa")
    box(s, 0, 5.05, 10, 0.08, fill=ORANGE, shape=MSO_SHAPE.RECTANGLE, name="Vạch cam bìa")
    text(s, 0.7, 0.75, 8.6, 0.4, [dict(text="ĐẠI HỌC BÁCH KHOA HÀ NỘI", size=14, bold=True, color=WHITE)])
    text(s, 0.7, 1.6, 8.6, 2.3, [dict(text=line, size=34 if i == 0 else 28, bold=True, color=WHITE, space_after=2)
                                 for i, line in enumerate(COVER_TITLE)])
    text(s, 0.7, 3.85, 8.6, 1.1, [dict(text=t, size=sz, bold=b, color=WHITE, space_after=4)
                                  for t, sz, b in COVER_SUB[:2]])
    text(s, 0.7, 5.35, 8.6, 1.9, [dict(text="Thành viên", size=13, bold=True, color=WHITE, space_after=3)] +
         [dict(text=m, size=12.5, color=WHITE, space_after=1) for m in MEMBERS], name="Thành viên")
    text(s, 6.3, 6.85, 3.0, 0.3, [dict(text="Hà Nội, 12/2026", size=12, color=WHITE, align=PP_ALIGN.RIGHT)])
    s.notes_slide.notes_text_frame.text = COVER_NOTES

# ================================================================ 2. Tóm tắt
s = content("Tóm tắt tiến độ", TAG[1], "Từ báo cáo 23/11 đến nay nhóm đã làm được gì?", notes=(
    "[≈ 1 phút] Bốn con số phía trên tóm tắt phần đã làm: bộ thu thập tự tìm được 78 miền con, chạy 16 host song song; "
    "chỉ mục đã gộp 3 nguồn và có 44.306 trang từ 65 miền con (dựng lại ngày 08/12); và phần tìm kiếm dùng 4 cách xếp hạng thuộc Chương 4. "
    "Bên dưới là ba nhóm việc: đã xong, thay đổi trong hai ngày 07–08/12, và việc còn lại."))
for k, (big, small) in enumerate([("78", "miền con tự phát hiện\n(23/11: 55 URL nhập tay)"),
                                  ("16", "host thu thập song song\n(23/11: 4 host)"),
                                  ("44.306", "trang trong chỉ mục\n(gộp 3 nguồn, 08/12)"),
                                  ("V1–V4", "cách xếp hạng theo\nChương 4 (VSM)")]):
    stat_card(s, 0.5 + k * 2.28, 1.25, 2.12, 1.25, big, small, big_size=26 if k < 3 else 24, small_size=11.5,
              fill=TINT if k == 3 else PANEL, name=f"Số liệu {k+1}")
card(s, 0.5, 2.75, 2.95, 3.0, "Đã hoàn thành", [
    "Crawler tối ưu, tự tìm miền con",
    "Infoseek: tìm kiếm trên Elasticsearch, triển khai tại infoseek.lattana.me",
    "Bảng điều khiển crawler",
    "Khử trùng lặp hai tầng (SHA-1, MinHash/LSH)"], name="Đã xong")
card(s, 3.53, 2.75, 2.95, 3.0, "Thay đổi 07–08/12", [
    "Xếp hạng theo Chương 4: V1–V4",
    "Gộp 3 nguồn, chỉ mục 44.306 trang",
    "Tên tiếng Việt cho V1–V4",
    "Bảng chỉ mục và số trang trùng trên dashboard",
    "Bỏ crawler theo chủ đề, dọn mã"], fill=TINT, line=RED, name="Thay đổi")
card(s, 6.56, 2.75, 2.95, 3.0, "Còn lại", [
    "Đánh giá kết quả (Chương 5)",
    "Nộp danh sách liên kết",
    "RSS, thu thập lại định kỳ"], name="Còn lại")
takeaway(s, 0.5, 5.95, 9.0, 0.95, [
    [B("Trọng tâm tuần tới: "), N("đánh giá kết quả V1–V4 trên chỉ mục 44.306 trang vừa dựng lại.")]], size=14)

# ================================================================ 3. Nhắc lại báo cáo 23/11
s = content("Nhắc lại báo cáo 23/11", TAG[2], "Thầy đã xem những gì ở lần báo cáo trước?", notes=(
    "[≈ 1 phút] Ngày 23/11 nhóm mới có phần thu thập: bộ thu thập Scrapy chạy từ hust.edu.vn và khoảng 55 miền con nhập "
    "tay, thu được 23.020 trang nội dung từ 48 miền con. Với câu hỏi có bao nhiêu trang nội dung trên hust.edu.vn, nhóm "
    "đếm được 5.107 trang và ước lượng khoảng 8.100 trang bằng capture-recapture với sitemap. Khử trùng lặp lúc đó chỉ "
    "bắt được bản giống hệt. Chưa có hệ thống tìm kiếm."))
card(s, 0.5, 1.25, 4.4, 3.4, "Bộ thu thập (Scrapy)", [
    "Xuất phát: hust.edu.vn + ≈ 55 miền con nhập tay",
    "Chuẩn hóa URL: https, bỏ www., #fragment, utm_*",
    "Lịch sự: robots.txt, 2 giây/yêu cầu mỗi host, AutoThrottle, lùi lại khi gặp 429",
    "Loại trang không phải nội dung: tệp, đăng nhập, tìm kiếm, phân trang, bẫy URL, 19 cổng đăng nhập",
    "Trích nội dung chính bằng trafilatura, lưu JSON lines"], name="Crawler 23/11")
card(s, 5.1, 1.25, 4.4, 3.4, "Kết quả lúc đó", [
    [B("23.020"), N(" trang nội dung từ 48 miền con")],
    [B("2.899"), N(" liên kết tài liệu pdf, docx, pptx")],
    [B("5.107"), N(" trang đếm được trên riêng hust.edu.vn")],
    [B("≈ 8.100"), N(" trang ước lượng (Lincoln–Petersen, crawl × sitemap)")],
    [N("Khử trùng lặp: "), B("chỉ bản giống hệt"), N(" (URL, canonical, SHA-1)")],
    [N("Tìm kiếm: "), B("chưa có")]], name="Kết quả 23/11")
takeaway(s, 0.5, 4.9, 9.0, 1.95, [
    [B("Cần cải thiện sau 23/11: "), N("tốc độ chậm (4 host song song), danh sách miền con nhập tay, nhiều lượt tải lãng phí "
                              "(≈ 1/4), chưa bắt được trang gần trùng.")],
    [B("Hướng đi đã đặt ra: "), N("đánh chỉ mục vào Elasticsearch (nền Lucene) với bộ phân tích tiếng Việt cho Nhiệm vụ 2.")]],
         size=13.5)

# ================================================================ 4. So sánh 23/11 vs 08/12
s = content("So sánh với báo cáo 23/11", TAG[2], notes=(
    "[≈ 1 phút 30 giây] Bảng này đặt hai lần báo cáo cạnh nhau. Điểm chính: mã nguồn gom về một repo và tự triển khai khi "
    "merge; miền con tự phát hiện; tốc độ tăng mà vẫn giữ 1 yêu cầu mỗi 2 giây cho mỗi host; thêm khử gần trùng khi đánh "
    "chỉ mục; và đã có hệ thống tìm kiếm với 4 cách xếp hạng thuộc Chương 4."))
table(s, 0.5, 0.95, 9.0, [1.6, 2.75, 4.65], [
    ["Hạng mục", "23/11", "08/12"],
    ["Mã nguồn", "repo riêng, chỉ có crawler", "repo IT4863-Infoseek-N1: crawler, tìm kiếm, dashboard; tự triển khai khi merge"],
    ["Miền con", "≈ 55 URL nhập tay", "78 host tự phát hiện (crawl, nhật ký chứng chỉ CT, DNS, liên kết)"],
    ["Tốc độ", "4 host cùng lúc", "16 host cùng lúc, vẫn 1 yêu cầu / 2 giây mỗi host"],
    ["Lượt tải lãng phí", "≈ 1/4 số lượt tải", "bỏ lịch công tác, liên kết hỏng, mẫu URL không sinh trang mới, host chết"],
    ["Khử trùng lặp", "chỉ giống hệt (URL, canonical, SHA-1)", "thêm gần trùng khi đánh chỉ mục: MinHash/LSH, Jaccard ≥ 0,9"],
    ["Dữ liệu", "23.020 trang (1 đợt)", "44.306 trang, 65 miền con sau gộp và khử trùng: đợt máy chủ 41.529, đợt 23/11 thêm 1.662, ts.hust.edu.vn 1.115"],
    ["Tìm kiếm", "chưa có", "Infoseek: V1–V4 theo Chương 4, giao diện web, infoseek.lattana.me"],
    ["Dashboard", "chưa có", "theo dõi, điều khiển, gộp dữ liệu, dựng lại chỉ mục, bảng trang trùng"]],
      size=11.5, row_h=0.6, name="Bảng so sánh", left_cols=(0, 1, 2), bold_cells=[(i, 0) for i in range(1, 10)])

# ================================================================ 5. Nhiệm vụ 1: thu thập
s = content("Nhiệm vụ 1: bộ thu thập sau tối ưu", TAG[3], "Crawler nhanh hơn và đầy đủ hơn như thế nào?", notes=(
    "[≈ 1 phút 30 giây] Bốn thay đổi. Một: không còn danh sách miền con nhập tay; script discover_subdomains.py tìm host "
    "từ nhật ký chứng chỉ CT, từ liên kết và kết quả crawl, và từ tên DNS phổ biến, rồi thử từng host một lần. Từ 08/12 "
    "nhóm không dùng danh sách URL của các nhóm khác nữa. Hai: chạy 16 host song song nhưng mỗi host vẫn 1 yêu cầu mỗi "
    "2 giây. Ba: dừng các mẫu URL không sinh trang mới, bỏ host lỗi liên tiếp. Bốn: ts.hust.edu.vn chặn máy chủ nên thu "
    "từ máy cá nhân rồi gộp, mỗi trang giữ một bản."))
card(s, 0.5, 1.25, 4.4, 2.6, "① Tự phát hiện miền con", [
    "Nguồn: nhật ký chứng chỉ CT (crt.sh), liên kết và kết quả crawl, tên DNS phổ biến",
    "Mỗi host được thử 1 lần, phân loại live / login / infra / lỗi",
    [B("78 host"), N(" thuộc hust.edu.vn; từ 08/12 không dùng danh sách URL của nhóm khác")]], name="Miền con")
card(s, 5.1, 1.25, 4.4, 2.6, "② Nhanh hơn, vẫn lịch sự", [
    [B("16 host"), N(" song song (trước: 4)")],
    "Mỗi host vẫn 1 yêu cầu, cách nhau ≈ 2 giây",
    "Trên môi trường mô phỏng: ≈ 2,6 lần số trang trong cùng thời gian"], name="Tốc độ")
card(s, 0.5, 4.05, 4.4, 2.8, "③ Bỏ lượt tải vô ích", [
    "Mẫu URL bị dừng nếu sau 25 lượt tải mà ≤ 5% sinh trang/liên kết mới",
    "Host lỗi 8 lần liên tiếp thì bỏ; tệp không phải HTML ngắt ngay ở header",
    "Bỏ lịch công tác theo tuần, tổ hợp bộ lọc của ts.hust.edu.vn",
    "Ước tính tiết kiệm ≈ 8.500 / 34.600 lượt tải của đợt 23/11"], name="Lượt tải")
card(s, 5.1, 4.05, 4.4, 2.8, "④ Thu từ nhiều máy, gộp một chỉ mục", [
    "ts.hust.edu.vn chặn máy chủ → thu từ máy cá nhân",
    "20.705 trang thu được, 18.038 chỉ là tổ hợp bộ lọc → còn 2.667 trang thật",
    "Gộp: mỗi URL giữ 1 bản (ưu tiên mã 200, nhiều chữ hơn, mới hơn), ghi lại nguồn của từng trang"],
     name="Gộp")

# ================================================================ 6. Khử trùng lặp hai tầng
s = content("Khử trùng lặp: hai tầng", TAG[3], "Trang trùng được loại ở đâu và bằng cách nào?", notes=(
    "[≈ 1 phút 30 giây] Tầng một chạy ngay khi thu thập: chuẩn hóa URL để một trang chỉ được tải một lần, kiểm tra canonical "
    "và địa chỉ sau chuyển hướng, rồi băm SHA-1 phần văn bản chính để bỏ bản giống hệt. Tầng hai chạy khi dựng chỉ mục, "
    "trên dữ liệu đã gộp từ nhiều nguồn: lại SHA-1 cho bản giống hệt, rồi MinHash với LSH cho bản gần trùng. Văn bản được "
    "cắt thành shingle 5 từ, chữ ký MinHash 128 hàm băm, LSH chỉ so các cặp cùng bucket. Hai trang là gần trùng khi "
    "Jaccard ước lượng ≥ 0,9 và có cùng tiêu đề, để tránh gộp nhầm các trang dùng chung khuôn mẫu."))
box(s, 0.5, 1.25, 4.3, 3.65, fill=PANEL, name="Tầng 1")
text(s, 0.65, 1.35, 4.0, 3.5, [
    dict(text="Tầng 1 · khi thu thập (crawler)", size=15, bold=True, color=RED, space_after=6),
    dict(runs=[B("Chuẩn hóa URL: "), N("https, bỏ www., #fragment, tham số theo dõi, sắp xếp query")], size=14, bullet=True),
    dict(runs=[B("Cùng trang, khác địa chỉ: "), N("canonical và URL sau chuyển hướng")], size=14, bullet=True),
    dict(runs=[B("Giống hệt: "), N("SHA-1 của văn bản chính")], size=14, bullet=True),
    dict(text="Đợt 23/11: bỏ 2.251 trang trùng địa chỉ và 1.699 trang giống hệt", size=13, italic=True, color=GREY)],
     name="Tầng 1 (chữ)")
arrow(s, 4.85, 3.05, 5.15, 3.05, color=RED, width=2.25)
box(s, 5.2, 1.25, 4.3, 3.65, fill=TINT, line=RED, name="Tầng 2")
text(s, 5.35, 1.35, 4.0, 3.5, [
    dict(text="Tầng 2 · khi dựng chỉ mục", size=15, bold=True, color=RED, space_after=6),
    dict(runs=[B("Giống hệt: "), N("SHA-1 trên dữ liệu đã gộp nhiều nguồn")], size=14, bullet=True),
    dict(runs=[B("Gần trùng: "), N("shingle 5 từ → MinHash 128 → LSH")], size=14, bullet=True),
    dict(runs=[B("Điều kiện: "), N("Jaccard ≥ 0,9 và cùng tiêu đề")], size=14, bullet=True),
    dict(runs=[N("Bỏ qua trang ngắn (< 300 ký tự, < 100 từ) vì dễ trùng khuôn mẫu")], size=14, bullet=True)],
     name="Tầng 2 (chữ)")
table(s, 0.5, 5.15, 9.0, [2.2, 3.4, 3.4], [
    ["Phương pháp", "Bắt được", "Dùng ở"],
    ["URL + canonical + SHA-1", "cùng trang, nhiều địa chỉ; bản giống hệt", "crawler (site_count, hust)"],
    ["MinHash + LSH (Jaccard ≥ 0,9)", "bản gần giống (khác ngày đăng, menu…)", "build_index.py, hiển thị trên dashboard"]],
      size=11.5, row_h=0.5, name="Bảng khử trùng", left_cols=(0, 1, 2))

# ================================================================ 6b. MinHash + LSH
s = content("Tìm trang gần trùng: MinHash + LSH", TAG[3], "Hai trang chỉ khác ngày đăng hay một dòng menu có phải là một?", notes=(
    "[≈ 2 phút] Hai trang tin thường giống nhau gần hết, chỉ khác ngày đăng hoặc một dòng menu, nên SHA-1 không bắt được. "
    "Bước 1: văn bản chính (đã chuyển chữ thường) được cắt thành các cụm 5 từ liên tiếp gọi là shingle; mỗi trang là một tập "
    "shingle. Bước 2: độ giống nhau của hai trang là hệ số Jaccard, bằng số shingle chung chia cho tổng số shingle khác nhau "
    "của cả hai. Ví dụ hai trang 100 shingle, chung 95: Jaccard = 95/105 ≈ 0,9. Bước 3: tính Jaccard trực tiếp cho mọi cặp "
    "trong 44.306 trang là gần 1 tỉ cặp, quá chậm. MinHash tóm mỗi trang thành chữ ký 128 số: với mỗi hàm băm giữ giá trị băm "
    "nhỏ nhất của các shingle. Tỉ lệ vị trí trùng nhau của hai chữ ký xấp xỉ Jaccard. Bước 4: LSH chia chữ ký thành các dải và "
    "đưa vào các thùng; chỉ những trang rơi vào cùng thùng mới được đem so, và tham số được chọn để bắt các cặp có Jaccard "
    "từ khoảng 0,9. Cuối cùng, một trang chỉ bị coi là gần trùng khi giống từ 0,9 và có cùng tiêu đề, để không gộp nhầm các "
    "trang chỉ toàn menu. Trang dưới 300 ký tự bị bỏ qua hoàn toàn, trang dưới 100 từ không đưa vào bước gần trùng."))
steps = [("① Shingle", "cắt văn bản thành\ncụm 5 từ liên tiếp"),
         ("② Jaccard", "|A ∩ B| / |A ∪ B|\ngiữa hai tập shingle"),
         ("③ MinHash", "chữ ký 128 số / trang,\nxấp xỉ Jaccard"),
         ("④ LSH", "chia chữ ký vào thùng,\nchỉ so trang cùng thùng")]
for k, (h_, d_) in enumerate(steps):
    x = 0.5 + k * 2.3
    box(s, x, 1.25, 2.05, 1.3, fill=TINT if k == 3 else PANEL, line=RED if k == 3 else None, name=f"Bước {k+1}")
    text(s, x + 0.08, 1.31, 1.89, 1.18, [dict(text=h_, size=15, bold=True, color=RED, align=PP_ALIGN.CENTER, space_after=3),
                                         dict(text=d_, size=12, align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
    if k < 3:
        arrow(s, x + 2.07, 1.9, x + 2.28, 1.9, color=RED, width=2)
card(s, 0.5, 2.8, 4.4, 2.75, "Ví dụ Jaccard", [
    [N("Shingle của “đại học bách khoa hà nội”: "), B("“đại học bách khoa hà”"), N(", "), B("“học bách khoa hà nội”")],
    "Hai trang tin, mỗi trang 100 shingle, chỉ khác dòng ngày đăng → chung 95",
    [N("Jaccard = 95 / (100 + 100 − 95) = 95 / 105 ≈ "), B("0,90")]], size=15, name="Ví dụ")
card(s, 5.1, 2.8, 4.4, 2.75, "Vì sao cần MinHash + LSH", [
    [N("So từng cặp trong 44.306 trang: "), B("≈ 1 tỉ cặp")],
    "MinHash: so 128 số thay vì cả tập shingle; tỉ lệ vị trí trùng ≈ Jaccard",
    "LSH: chỉ so các trang rơi vào cùng thùng, gần như tuyến tính theo số trang"], size=15, name="Lý do")
takeaway(s, 0.5, 5.75, 9.0, 1.15, [
    [B("Gần trùng khi: "), N("Jaccard ≥ 0,9 và cùng tiêu đề (tránh gộp nhầm trang chỉ toàn menu).")],
    [B("Bỏ qua: "), N("trang < 300 ký tự (cả hai bước), trang < 100 từ (bước gần trùng).")]], size=13.5)

# ================================================================ 7. Nhiệm vụ 2: hệ thống tìm kiếm
s = content("Nhiệm vụ 2: hệ thống tìm kiếm Infoseek", TAG[4], "Từ trang đã thu thập đến kết quả tìm kiếm", notes=(
    "[≈ 1 phút 30 giây] Dữ liệu từ các đợt thu thập được gộp, khử trùng lặp, tách từ tiếng Việt bằng pyvi rồi đánh chỉ "
    "mục vào Elasticsearch. Mỗi trang có 5 miền: tiêu đề, h1, mô tả, anchor text của các liên kết trỏ đến và nội dung. "
    "Số liên kết trỏ đến mỗi trang được đếm từ đồ thị liên kết để làm điểm chất lượng tĩnh g(d). Giao diện web có gợi ý khi gõ, snippet có "
    "tô sáng, ngày đăng, lọc theo miền con và so sánh hai cách xếp hạng cạnh nhau. Hệ thống chạy trên máy chủ và tự triển "
    "khai lại khi merge vào nhánh main."))
steps = [("Dữ liệu thu thập", "3 nguồn, JSON lines"), ("Gộp + khử trùng", "SHA-1, MinHash/LSH"),
         ("Tiền xử lý", "tách từ pyvi,\nanchor, số liên kết đến"), ("Elasticsearch", "5 miền, lnc.ltc\n(scripted similarity)"),
         ("Giao diện web", "infoseek.lattana.me")]
for k, (h_, d_) in enumerate(steps):
    x = 0.5 + k * 1.84
    box(s, x, 1.3, 1.62, 1.35, fill=TINT if k == 3 else PANEL, line=RED if k == 3 else None, name=f"Bước {k+1}")
    text(s, x + 0.07, 1.36, 1.48, 1.23, [dict(text=h_, size=12.5, bold=True, color=RED, align=PP_ALIGN.CENTER, space_after=2),
                                         dict(text=d_, size=10.5, align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
    if k < 4:
        arrow(s, x + 1.64, 1.97, x + 1.82, 1.97, color=RED, width=2)
card(s, 0.5, 2.95, 4.4, 2.75, "Chỉ mục", [
    "5 miền: title, h1, description, anchor, content",
    "Bộ phân tích tiếng Việt: lowercase, asciifolding giữ bản gốc → tìm có dấu và không dấu",
    "Lưu ||d|| từng miền khi đánh chỉ mục cho chuẩn hóa cosine",
    "Số liên kết đến làm điểm chất lượng tĩnh g(d)"], name="Chỉ mục")
card(s, 5.1, 2.95, 4.4, 2.75, "Giao diện", [
    "Gợi ý tiêu đề khi gõ",
    "Snippet tô sáng, ngày đăng, đường dẫn trang",
    "Lọc theo miền con",
    "So sánh hai cách xếp hạng cạnh nhau; xem điểm số",
    "Tên cách xếp hạng bằng tiếng Việt (08/12)"], name="Giao diện")
takeaway(s, 0.5, 5.9, 9.0, 0.95, [
    [B("Triển khai: "), N("chạy trên máy chủ, tự cập nhật khi merge vào main (CI chạy kiểm thử trước).")]], size=13.5)

# ================================================================ 8. Xếp hạng theo Chương 4
s = content("Xếp hạng theo Chương 4", TAG[4], "Bốn cách xếp hạng V1–V4, mỗi cách thêm một kỹ thuật", notes=(
    "[≈ 2 phút] Hệ thống dùng bốn cách xếp hạng, đều thuộc Chương 4. V1 là "
    "cosine theo sơ đồ SMART lnc.ltc trên tiêu đề và nội dung: tài liệu dùng 1 + log tf, không idf, chuẩn hóa cosine; truy "
    "vấn dùng 1 + log tf nhân idf, chuẩn hóa cosine. V2 thêm chuẩn hóa độ dài có điểm xoay với độ dốc 0,75. V3 tính điểm "
    "theo miền có trọng số trên 5 miền, tổng trọng số bằng 1, cộng thêm điểm cho truy vấn khớp nguyên cụm từ. V4 cộng "
    "điểm chất lượng tĩnh g(d), ở đây tính theo số liên kết đến: g(d) = log(1 + số liên kết đến) / log(1 + số lớn nhất), net-score = sim(q,d) + w·g(d). Mặc định là V4, "
    "mốc so sánh là V1."))
table(s, 0.5, 1.2, 9.0, [0.6, 3.6, 3.3, 1.5], [
    ["", "Kỹ thuật", "Công thức / tham số", "Mục Ch04"],
    ["V1", "Cosine SMART lnc.ltc, tiêu đề + nội dung", "d: 1+log tf, cosine · q: (1+log tf)·log(N/df), cosine", "mục 3"],
    ["V2", "V1 + chuẩn hóa độ dài có điểm xoay", "pivot = ||d|| trung bình, độ dốc s = 0,75", "mục 3"],
    ["V3", "Tính điểm theo miền có trọng số, 5 miền + ưu tiên cụm từ", "RSV = Σ gᵢ·sᵢ(d,q), Σ gᵢ = 1; thưởng cụm từ 0,1", "mục 6–7"],
    ["V4", "V3 + điểm chất lượng tĩnh g(d) theo số liên kết đến", "net-score = sim(q,d) + w·g(d), w = 0,2; g(d) = log(1+in)/log(1+in_max)", "mục 5"]],
      size=11.5, row_h=0.62, name="Bảng V1-V4", left_cols=(1, 2), hl_rows=(4,),
      bold_cells=[(i, 0) for i in range(1, 5)])
table(s, 0.5, 4.5, 9.0, [1.8] * 5, [
    ["title", "h1", "description", "anchor", "content"],
    ["0,30", "0,15", "0,10", "0,15", "0,30"]], size=11.5, row_h=0.4, name="Trọng số miền", left_cols=())
text(s, 0.5, 5.35, 9.0, 0.3, [dict(text="Trọng số miền gᵢ mặc định của V3/V4; sẽ học lại trên 15 truy vấn huấn luyện "
                                        "(Ch04 mục 7).", size=11, italic=True, color=GREY)])
takeaway(s, 0.5, 5.85, 9.0, 1.0, [[B("Mặc định: "), N("V4. Mốc so sánh (baseline): V1.")]], size=13)

# ================================================================ 9. Hạ tầng
s = content("Hạ tầng triển khai: máy chủ infinity-server", "4 · TRIỂN KHAI",
            "Hệ thống đang chạy trên phần cứng nào?", notes=(
    "[≈ 1 phút] Toàn bộ hệ thống chạy trên một máy chủ tự dựng của nhóm: một laptop Acer Predator G3-571 cài Debian 13. "
    "CPU Intel Core i5-7300HQ 4 nhân, 16 GB RAM, một SSD SATA 128 GB làm ổ hệ thống và một HDD SATA 500 GB. Trên đó chạy Elasticsearch 8.15 trong Docker với heap 1 GB, "
    "giao diện tìm kiếm infoseek-web, bảng điều khiển crawler, Caddy làm reverse proxy HTTPS cho infoseek.lattana.me, và "
    "một GitHub Actions runner để tự triển khai khi merge vào main."))
table(s, 0.5, 1.2, 4.6, [1.35, 3.25], [
    ["Thành phần", "Thông số"],
    ["Máy", "Laptop Acer Predator G3-571"],
    ["CPU", "Intel Core i5-7300HQ, 4 nhân, tối đa 3,5 GHz"],
    ["RAM", "16 GB, swap 6 GB"],
    ["Ổ SSD", "128 GB SSD SATA (Kingston), ổ hệ thống"],
    ["Ổ HDD", "500 GB HDD SATA 5.400 vòng/phút (HGST)"],
    ["Hệ điều hành", "Debian 13 (trixie), kernel 6.12"],
    ["Hoạt động", "chạy liên tục 26 ngày"]],
      size=13, row_h=0.6, name="Bảng phần cứng", left_cols=(0, 1), bold_cells=[(i, 0) for i in range(1, 8)])
card(s, 5.3, 1.2, 4.2, 4.8, "Dịch vụ đang chạy", [
    [B("Elasticsearch 8.15"), N(" (Docker, heap 1 GB): chỉ mục tìm kiếm")],
    [B("infoseek-web"), N(": giao diện và API tìm kiếm")],
    [B("infoseek-crawler"), N(": bảng điều khiển, chạy các đợt thu thập")],
    [B("Caddy"), N(": reverse proxy HTTPS, mật khẩu cho /crawler và /judge")],
    [B("GitHub Actions runner"), N(": tự triển khai khi merge vào main")]], size=14.5, name="Dịch vụ")
takeaway(s, 0.5, 6.15, 9.0, 0.75, [
    [B("Một máy tự vận hành: "), N("thu thập, đánh chỉ mục và phục vụ tìm kiếm tại infoseek.lattana.me.")]],
         size=13)

# ================================================================ 10. Dashboard
s = content("Bảng điều khiển crawler", TAG[5], "infoseek.lattana.me/crawler (có mật khẩu)", notes=(
    "[≈ 1 phút] Bảng điều khiển giúp cả nhóm dùng chung máy chủ: xem từng trang đã thu thập và biểu đồ phân tích, bắt đầu, "
    "tạm dừng, chạy tiếp các lần thu thập, tìm miền con, tải lên và gộp dữ liệu từ máy khác, rồi dựng lại chỉ mục. Ngày "
    "08/12 thêm bảng Chỉ mục tìm kiếm: số trang đọc vào, số trang được đánh chỉ mục, số bản giống hệt và gần trùng bị bỏ, "
    "số trang theo nguồn và theo miền con, và danh sách từng cặp trang trùng kèm độ Jaccard để kiểm tra bằng mắt."))
card(s, 0.5, 1.25, 4.4, 4.2, "Chức năng", [
    "Duyệt từng trang đã thu thập: văn bản, metadata, liên kết",
    "Biểu đồ phân tích: theo miền con, độ sâu, lý do bỏ qua",
    "Điều khiển: bắt đầu, tạm dừng, chạy tiếp, dừng",
    "Tab Miền con và tác vụ Tìm miền con",
    "Tải lên, gộp dữ liệu từ nhiều máy",
    "Dựng lại chỉ mục tìm kiếm"], name="Chức năng")
card(s, 5.1, 1.25, 4.4, 4.2, "Mới: bảng Chỉ mục tìm kiếm (PR 14)", [
    "Số trang đọc vào và số trang được đánh chỉ mục",
    "Số bản giống hệt và gần trùng đã bỏ",
    "Số trang theo nguồn (đợt máy chủ, nov23, ts_mac) và theo miền con",
    "Danh sách cặp trang bị bỏ / được giữ, kèm Jaccard, thấp nhất trước để dễ kiểm tra"],
     fill=TINT, line=RED, name="Bảng chỉ mục")
takeaway(s, 0.5, 5.7, 9.0, 1.15, [
    [B("Bỏ (PR 16): "), N("tab Chủ đề và crawler theo chủ đề, vì đề tài chỉ cần thu thập toàn bộ hust.edu.vn.")]], size=13.5)

# ================================================================ 11. Thay đổi 07–08/12
s = content("Các thay đổi ngày 07–08/12", TAG[6], "Bảy pull request đã merge vào main", notes=(
    "[≈ 1 phút 30 giây] Trong hai ngày gần đây nhóm merge bảy pull request. Quan trọng nhất là PR 15: xếp hạng theo "
    "Chương 4 (V1–V4). PR 14 thêm bảng chỉ mục trên dashboard. Các PR 16 đến 19 dọn mã: bỏ crawler theo "
    "chủ đề, không dùng danh sách URL của nhóm khác khi tìm miền con, xóa mã không dùng. PR 20 đổi tên các cách xếp hạng "
    "sang tiếng Việt trên giao diện."))
table(s, 0.5, 1.2, 9.0, [0.7, 2.2, 6.1], [
    ["PR", "Phần", "Nội dung"],
    ["#14", "Dashboard", "Bảng Chỉ mục tìm kiếm: số trang trùng đã bỏ, số trang theo nguồn và theo miền con"],
    ["#15", "Tìm kiếm", "Xếp hạng theo Chương 4: V1–V4"],
    ["#16", "Crawler, dashboard", "Bỏ crawler theo chủ đề và tab Chủ đề"],
    ["#17", "Tìm miền con", "Bỏ tùy chọn --lists: không dùng danh sách URL của các nhóm khác"],
    ["#18", "Mã nguồn", "Xóa mã thừa của crawler theo chủ đề, cập nhật cây thư mục trong README"],
    ["#19", "Mã nguồn", "Xóa ircrawler/dedup.py: khử trùng nằm trong site_count.py và build_index.py"],
    ["#20", "Giao diện", "Tên tiếng Việt cho các cách xếp hạng V1–V4"]],
      size=12, row_h=0.56, name="Bảng PR", left_cols=(1, 2), hl_rows=(2,), bold_cells=[(i, 0) for i in range(1, 8)])
takeaway(s, 0.5, 5.9, 9.0, 0.95, [
    [B("Kết quả: "), N("hệ thống bám sát nội dung đã học, dữ liệu là của riêng nhóm, mã gọn hơn để bảo vệ.")]], size=13.5)

# ================================================================ 12. Việc còn lại
s = content("Việc còn lại và kế hoạch", TAG[7], notes=(
    "[≈ 1 phút 30 giây] Chỉ mục đã được gộp từ 3 nguồn và dựng lại ngày 08/12 với 44.306 trang. Việc tiếp theo là đánh giá "
    "kết quả theo Chương 5: chấm các kết quả đã gộp (pool) trên trang /judge, học trọng số miền, rồi báo cáo P@10, R-Precision, MAP, nDCG@10 và MRR cho V1–V4. Danh sách liên kết cho repo chung của lớp đã được chuẩn bị nhưng chưa nộp; sẽ dựng lại "
    "từ dữ liệu đã gộp rồi nộp. Các yêu cầu khác trong slide bài giảng như lấy tin qua RSS và thu thập lại 3 giờ một lần chưa làm."))
table(s, 0.5, 1.0, 9.0, [0.5, 4.4, 2.6, 1.5], [
    ["#", "Việc", "Ghi chú", "Ưu tiên"],
    ["1", "Đánh giá kết quả (Ch05): chấm pool trên /judge, học trọng số miền", "P@10, R-Prec, MAP, nDCG@10, MRR cho V1–V4", "cao"],
    ["2", "Nộp danh sách liên kết vào repo chung của lớp", "dựng lại từ dữ liệu đã gộp rồi nộp", "cao"],
    ["3", "Chạy tiếp đợt thu thập trên máy chủ bằng mã mới", "đợt này bắt đầu trước bản tối ưu", "cao"],
    ["4", "Lấy tin qua RSS của hust.edu.vn", "chưa làm", "trung bình"],
    ["5", "Thu thập lại 3 giờ/lần: cập nhật trang thay đổi, xóa trang mất", "theo lịch 23–29/12", "trung bình"],
    ["6", "Slide, báo cáo PDF, demo trực tiếp", "buổi bảo vệ 12/01", "—"]],
      size=12, row_h=0.62, name="Bảng việc còn lại", left_cols=(1, 2),
      color_cells={(i, 3): RED for i in range(1, 4)}, bold_cells=[(i, 3) for i in range(1, 4)])
takeaway(s, 0.5, 5.75, 9.0, 1.1, [
    [B("Thứ tự: "), N("đánh giá kết quả → nộp danh sách liên kết → RSS và thu thập định kỳ.")]],
         size=13.5)

# ================================================================ 13. Cảm ơn
if USE_TEMPLATE:
    sldIdLst.append(thanks_id)
else:
    s = prs.slides.add_slide(L_CONTENT)
    box(s, 0, 0, 10, 7.5, fill=RED, shape=MSO_SHAPE.RECTANGLE, name="Nền cảm ơn")
    box(s, 0, 4.35, 10, 0.08, fill=ORANGE, shape=MSO_SHAPE.RECTANGLE, name="Vạch cam")
    text(s, 0.7, 2.4, 8.6, 1.2, [dict(text="Xin cảm ơn thầy!", size=40, bold=True, color=WHITE, align=PP_ALIGN.CENTER)],
         anchor=MSO_ANCHOR.MIDDLE)
    text(s, 0.7, 3.5, 8.6, 0.6, [dict(text="Nhóm mong nhận được góp ý.", size=18, color=WHITE, align=PP_ALIGN.CENTER)])
    text(s, 0.7, 4.7, 8.6, 0.9, [dict(text="infoseek.lattana.me", size=16, bold=True, color=WHITE, align=PP_ALIGN.CENTER),
                                 dict(text="github.com/infinityrbx/IT4863-Infoseek-N1", size=14, color=WHITE,
                                      align=PP_ALIGN.CENTER)])

prs.save(str(OUT))
print(f"{'template' if USE_TEMPLATE else 'không có template, tự vẽ khung'} -> {OUT} ({len(prs.slides)} slide)")
