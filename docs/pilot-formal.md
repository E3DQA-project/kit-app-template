# Pilot 正式段與相機軌跡

從 SSD Kit fork 的根目錄執行。未設定兩個 PILOT_FORMAL 變數時，原有 Pilot 仍止於練習。啟用後請使用主持人分配的受試者代碼，勿輸入姓名。軌跡與評分會一起儲存，正式施測前應確認知情同意範圍及儲存目錄存取權限。

```bash
PILOT_FORMAL_ITEMS=/absolute/path/study.json \
PILOT_FORMAL_DIR=/absolute/path/study-results \
PILOT_RATING_DIR=/absolute/path/practice-results \
./run_pilot.sh
```

正式題單為非空 JSON 陣列，逐項使用 mode 和 path。模式為 interactive（Matrix NuRec USDZ）或 video（832 × 480，24 fps，600 幀的 MP4）。路徑須為絕對路徑，依題單順序呈現。練習另由 PILOT_ITEMS 指定，預設沿用 pilot_demo.json。請自行以研究核定題單取代範例。程式不自行選題、排序或限制探索時間。正式段沿用目前 Pilot 五級 E/F/C 題目及影片逐項無法判定，與舊版 MOS 入口分開。

```json
[
  {"mode":"interactive","path":"/absolute/path/scene.usdz"},
  {"mode":"video","path":"/absolute/path/clip.mp4"}
]
```

完成練習後受試者按「開始正式評分」。正式輸出目錄和練習目錄需分開。每題在提交時寫入 `<PILOT_FORMAL_DIR>/<session_id>/<三位題號>.json`，以 participant_code、session_id、phase、item、asset 對應參與者與場景。每個工作階段會產生新的 UUID。練習檔不含代碼或軌跡。

每題正式互動從開始探索到要求結束，依 Kit 更新取樣，包含停留。影片題無 trajectory。時間戳採單調時鐘，實際頻率隨負載改變，分析速度時使用相鄰時間差。trajectory 內含 started_at（UTC）、camera_path、up_axis、meters_per_unit 和 samples。

| 欄位 | 意義 |
|---|---|
| t_ns | 自探索開始經過的奈秒 |
| position_xyz | USD 舞台世界座標，單位是 stage unit |
| orientation_xyzw | 相機局部到世界的單位四元數，實部 w 在最後 |
| forward_xyz | 局部 −Z 對應的世界方向，局部 +Y 為相機上方 |

以上為 Kit 畫面使用的舞台座標，含 Pilot 載入時的軸向處理。meters_per_unit 是 USD 中繼資料，生成場景尺度未必經真實量測。記錄的是虛擬相機，沒有記錄實體眼動、滑鼠鍵盤事件或受試者影像。

軌跡在作答前暫存記憶體，提交後在同一個 JSON 一併發佈，避免每幀寫 NAS。輸出檔案系統須支援 hard link。寫入失敗可重試，既有不同內容不覆蓋。未提交就退出或閃退會失去當題軌跡。已提交的檔案保留，未實作跨程序續答。
