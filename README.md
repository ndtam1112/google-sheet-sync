# Google Sheet Sync

Script nay doc tab `CNVP` cua file nguon, sau do tach thanh 2 payload va dong bo sang 2 tab trong file dich:

- `pl03_1`
- `nhieu_tieu_chi`

## Sheet dang su dung

- Nguon:
  - file: `127MR8zXwvT6V0muCAZR8u-SKj5hW-gmzDtXm4vLyDBI`
  - tab: `CNVP`
  - `gid=1373094185`
- Dich:
  - file: `1FOGaJkjpQzk3NSNUIjcfaY12ueKkKfWbxrUEBlfsAj8`
  - tab `pl03_1`: `gid=0`
  - tab `nhieu_tieu_chi`: `gid=281377162`

## Mapping

Field match chinh:

- `STT` o cot `C` cua nguon -> `phuong_id`
- bo qua moi dong co `STT = Tong` hoac khong phai so

Payload cho tab dich `pl03_1`:

- `chi_nhanh_id`
- `lanh_dao_id`
- `phuong_id`
- `ten_dvhc`
- `can_nhap_csdl` <- cot `E`
- `da_doi_soat_va_cap_nhat_csdl` <- cot `F`

Payload cho tab dich `nhieu_tieu_chi`:

- `ten_chi_nhanh`
- `lanh_dao_phu_trach`
- `phuong_id`
- `ten_dvhc`
- `phai_hoan_thien` <- cot `H`
- `du_3_tieu_chi` <- cot `I`
- `chua_hoan_thien` <- cot `K`

`chi_nhanh_id` va `lanh_dao_id` duoc danh theo thu tu xuat hien cua nhom trong tab `CNVP`.

## Cai dat

1. Tao file `.env` tu `.env.example`
2. Cach de doi link nguon/test nhanh nhat la sua `SOURCE_SHEET_URL`
3. Neu muon, ban van co the dung cap `SOURCE_SPREADSHEET_ID` + `SOURCE_GID`
4. Tuong tu voi file dich, co the dung:
   - `TARGET_PL03_1_URL`
   - `TARGET_NHIEU_TIEU_CHI_URL`
5. Hoac giu kieu cau hinh `TARGET_SPREADSHEET_ID` + cac `GID`
6. Tao service account trong Google Cloud
7. Enable `Google Sheets API` va `Google Drive API`
8. Download file JSON cua service account
9. Dat duong dan file JSON vao `GOOGLE_SERVICE_ACCOUNT_FILE`
10. Share sheet dich cho email service account voi quyen `Editor`
11. Cai dependency:

```powershell
py -m pip install -r requirements.txt
```

## Lenh chay

Kiem tra logic flatten co khop sheet dich hien tai khong:

```powershell
py sync_gsheet.py --compare
```

Lenh nay se so sanh ca 2 tab dich.

Dong bo 1 lan:

```powershell
py sync_gsheet.py --once
```

Dong bo ngay ca khi hash nguon khong doi:

```powershell
py sync_gsheet.py --force
```

Theo doi va dong bo 5 phut/lần:

```powershell
py sync_gsheet.py --watch --interval 300
```

## Van hanh tu dong

Neu muon chay lien tuc tren Windows, dung `Task Scheduler` va goi:

```powershell
py D:\Project\google-sheet-sync\sync_gsheet.py --watch --interval 300
```

Hoac chay `--once` theo lich moi 5 phut neu khong muon de tien trinh treo lien tuc.
