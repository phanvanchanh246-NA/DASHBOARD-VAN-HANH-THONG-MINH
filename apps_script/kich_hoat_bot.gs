/**
 * Kích hoạt BOT báo cáo Telegram NGAY khi Google Sheet có số liệu mới.
 *
 * Lịch "schedule" của GitHub Actions không đáng tin (thực tế chỉ chạy vài lần mỗi ngày), nên script này chạy
 * trong Google Apps Script, MỖI PHÚT (6h–23h) kiểm tra 5 tab số liệu của BOT. Thấy tab nào thay đổi (thêm dòng / đổi ngày
 * cuối) thì gọi GitHub chạy workflow "BOT báo cáo Telegram" ngay. BOT tự kiểm tra ngày đó đã đủ số liệu chưa và
 * mỗi ngày chỉ gửi một lần, nên gọi thừa cũng không gửi trùng.
 *
 * CÀI ĐẶT (làm một lần):
 *  1. Tạo token GitHub: github.com → Settings → Developer settings → Personal access tokens → Fine-grained tokens
 *     → Generate new token. Repository access: Only select repositories → DASHBOARD-VAN-HANH-THONG-MINH.
 *     Permissions → Repository permissions → Actions: Read and write. Generate, copy token.
 *  2. Mở https://script.google.com → New project → xoá nội dung mẫu, dán TOÀN BỘ file này → Save.
 *  3. Project Settings (bánh răng) → Script Properties → Add script property:
 *       GITHUB_TOKEN = <token vừa tạo>
 *  4. Quay lại Editor, chọn hàm  caiDat  → Run → cấp quyền (đọc Google Sheet, kết nối ra ngoài).
 *     caiDat tạo trigger chạy kiemTra mỗi phút. Muốn thử ngay: chọn hàm  chayBotNgay  → Run.
 *  Gỡ: chọn hàm  goCaiDat  → Run.
 */

const SHEET_ID = '1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4';
// gid các tab BOT đọc: GTC tổng, sản lượng theo ca, năng suất nhân viên theo ca, tỷ lệ trả hàng, KPI
const GIDS = [1806026577, 2040493559, 1428607068, 452321599, 1344197558];
const REPO = 'phanvanchanh246-NA/DASHBOARD-VAN-HANH-THONG-MINH';
const WORKFLOW = 'bot-gtc.yml';
const CACH_TOI_THIEU_PHUT = 3;   // sheet đang được dán dần: gọi BOT tối đa 3 phút một lần

const GIO_TU = 6, GIO_DEN = 23;  // chỉ kiểm tra từ 6h đến trước 23h giờ Việt Nam (tiết kiệm hạn mức chạy của Google)

function kiemTra() {
  const gio = Number(Utilities.formatDate(new Date(), 'Asia/Ho_Chi_Minh', 'H'));
  if (gio < GIO_TU || gio >= GIO_DEN) return;
  const props = PropertiesService.getScriptProperties();
  const ss = SpreadsheetApp.openById(SHEET_ID);
  const dau = GIDS.map(function (gid) {
    const sh = ss.getSheets().filter(function (s) { return s.getSheetId() === gid; })[0];
    if (!sh) return gid + ':?';
    const n = sh.getLastRow();
    const cuoi = n > 1 ? sh.getRange(n, 1, 1, Math.min(sh.getLastColumn(), 4)).getDisplayValues()[0].join('|') : '';
    return gid + ':' + n + ':' + cuoi;
  }).join(';');
  if (dau === props.getProperty('DAU_VET')) return;              // không có gì mới
  const luc = Number(props.getProperty('LAN_GOI') || 0);
  if (Date.now() - luc < CACH_TOI_THIEU_PHUT * 60 * 1000) return; // vừa gọi, đợi lần sau (dấu vết chưa lưu)
  if (goiBot()) {
    props.setProperty('DAU_VET', dau);
    props.setProperty('LAN_GOI', String(Date.now()));
  }
}

function goiBot() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('Chưa đặt Script Property GITHUB_TOKEN.');
  const r = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/' + WORKFLOW + '/dispatches', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    payload: JSON.stringify({ ref: 'main' }),
  });
  if (r.getResponseCode() !== 204) {
    console.error('GitHub trả lỗi ' + r.getResponseCode() + ': ' + r.getContentText().slice(0, 300));
    return false;
  }
  console.log('Đã gọi BOT.');
  return true;
}

function chayBotNgay() { goiBot(); }

function caiDat() {
  goCaiDat();
  ScriptApp.newTrigger('kiemTra').timeBased().everyMinutes(1).create();
  kiemTra();
}

function goCaiDat() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'kiemTra') ScriptApp.deleteTrigger(t);
  });
}
