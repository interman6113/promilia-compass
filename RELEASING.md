# 維護者如何發布新版

玩家只需要 [PromiliaCompass.exe](https://github.com/interman6113/promilia-compass/releases/latest/download/PromiliaCompass.exe)。這份說明供發布者使用。`release.py` 不會被打包進玩家使用的程式，也不會連線到 GitHub。

## 版本與相容性

1. 在 `atlas.py` 更新 `VERSION`，同步修改 `win_version.txt` 的數字與字串版本。正式版採用遞增的 `X.Y.Z`，標籤為 `vX.Y.Z`。
2. 保留 `assets/release-key.txt` 的公鑰、原有更新通訊格式、檔案名稱及 `--self-test X.Y.Z`、`--finish-update` 行為。更新仍使用使用者啟動時的原檔名。調整 `progress.json` 格式時要保留舊檔遷移與回復能力。
3. 一般 commit、推送分支、建立標籤或編輯 README 都不會直接提示玩家。工具查詢 [GitHub 最新正式版 API](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)，只接受版本較高、附檔完整且通過簽章驗證的正式版。

## 建置及簽章

打包前先確認 `assets/local-layers.json` 是否存在。這份本機索引含每日寶箱、其他探索點位、頭像、屬性圖示和工種資料，預設不進 Git，但 PyInstaller 仍會將工作目錄的整個 `assets` 資料夾打包。公開版若沒有取得相應資料及圖片的散布許可，請在乾淨的工作目錄建置，不要附帶這份索引。請在版本說明標出該版是否含每日寶箱和其他探索。建立個人版索引的方法見 [README](README.md#選用的本機分類索引)。

同時檢查選用的 `assets/local-guide.json`。它含 Wiki 奇波、因子、頭像及字形資料，預設只供本機使用。請依資料來源的散布許可決定是否納入正式版，並在版本說明標明是否含餵食圖鑑。建置步驟見 [README](README.md#選用的本機奇波與因子圖鑑)。這兩份本機索引都可以獨立省略。

Windows x64 使用 Python 3.13。在乾淨工作目錄開啟 PowerShell，逐步確認每條指令成功。建置用的套件見 `requirements.txt`，讀取本機發布金鑰另需 `pywin32`。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s . -v
.\.venv\Scripts\python.exe main.py --self-test
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm StarEggMap.spec
.\.venv\Scripts\python.exe -m pip install pywin32
.\.venv\Scripts\python.exe release.py sign
.\.venv\Scripts\python.exe release.py verify
```

`sign` 會執行本機建置的 `dist\StarEggMap.exe --self-test X.Y.Z`。只對自己確認過的程式碼執行此步驟。通過後才複製為發布檔、簽署並再次驗證。若已有同名發布檔，請先移到其他地方留存，工具不會覆寫。記下輸出的 SHA-256，以便在 Release 說明中提供給玩家核對。

## 推送與建立 GitHub Release

1. 檢查 `git status` 與 `git diff --cached`。只提交原始碼、公開金鑰、必要素材和說明，排除玩家資料、私人截圖、除錯紀錄、私鑰與 EXE。
2. 將測試過的 commit 推送到 `main`。以對應的 `vX.Y.Z` 標籤指向該 commit，推送標籤。已發布版本請另開新版修正，避免替換同名的舊檔。
3. 在 [GitHub Releases](https://github.com/interman6113/promilia-compass/releases) 選擇該標籤建立草稿。寫上更新內容、使用方法、SHA-256 和風險提示。上傳下表兩個檔案，檔名與大小寫都要相同。原始碼封存檔由 GitHub 提供。

| 檔案 | 用途 |
| --- | --- |
| `dist\PromiliaCompass.exe` | Windows 單檔執行版。玩家只需下載這個檔案。 |
| `dist\PromiliaCompass.exe.sig` | 64 位元組的簽章，供已安裝的工具自動驗證。 |

4. 確認兩個附件皆上傳成功，並核對 [GitHub 附件資訊](https://docs.github.com/en/rest/releases/assets) 中 EXE 的 `digest` 與本機 SHA-256 一致。設定為最新正式版後發布，不勾選預覽版。
5. 使用不需登入的直載連結，在新的資料夾下載兩個附件。以同一標籤的 `python release.py verify --directory <下載資料夾>` 檢查。`verify` 只讀取檔案，不會啟動下載的程式。再以舊版確認顯示更新、能重開並保留本機資料。

## 金鑰保管與復原

- 發布私鑰使用 [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 保護，放在目前維護者帳戶的 `%LOCALAPPDATA%\PromiliaCompassPublisher\release-ed25519.dpapi`。公鑰內建於玩家程式。更換 Windows 帳戶或重灌前，請預先做好加密備份。
- 備份與還原另需安裝 `pywin32` 和 `cryptography>=40`。在互動式終端執行 `python release.py backup-key <專案以外的備份路徑.pem>`，依提示輸入長密碼。將加密檔與密碼分開離線保管。切勿上傳金鑰、備份或密碼到 GitHub。
- 換機後用 `python release.py restore-key <備份路徑.pem>` 還原。程式會先比對專案公鑰，再為目前的 Windows 帳戶加密存放，不覆蓋現有私鑰。原金鑰與備份都遺失時，舊客戶端無法信任新金鑰，需請使用者手動取得並驗證新版本。

## 更新程式的驗收重點

- `updates.py` 依序驗證專案、正式版頻道、版本、檔名、檔案大小和 SHA-256 所組成的訊息。`.sig` 是對 `Release.message()` 的 Ed25519 簽章，無法用一般文字檔取代。下載目標限制在指定的 GitHub HTTPS 主機。
- `installer.py` 讓獨立的舊版副本先測試新版，接著等待主程式存檔並關閉。重新啟動時採用 [PyInstaller 的獨立執行環境](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#restarting-the-application-itself)，避免舊版解壓縮資料夾被移除後影響新版。
- 驗收時請覆蓋中文檔名、含空白的路徑、取消、離線、壞檔、啟動失敗和正常升級。若系統斷電或檔案鎖定使自動還原失敗，先保留進度檔，再從正式發布頁下載經驗證的版本。不要執行來源不明的暫存檔。
