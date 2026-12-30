# Ellipse Calibration

橢圓近似場景的方位和尺度。未來產生候選路徑時，橢圓內部與邊界構成有效探索範圍。這版只用邊界單圈供人檢查，不推論可通行性或品質代表性。

## 啟動

在具備圖形桌面、RTX GPU、Kit 110.2 與 ffmpeg 的環境執行。這台工作站可使用既有套件，不需要重建或覆蓋原部署。

```bash
source /opt/conda/etc/profile.d/conda.sh
conda activate pierce_base
tmux new-session -A -s kit-app-template
# 在該 session 的新視窗執行
cd /home/pierce/.codex/worktrees/ellipse/kit-app-template
KIT_RELEASE=/mnt/gen5_SSD/pierce/kit-app-template/_build/linux-x86_64/release ./run_ellipse_viewer.sh
```

## 操作

1. 在 E3DQA Scene Browser 指定含自包含 USDZ 的資料夾，Scan 後按 Load，等候 camera OK。示範使用 Matrix-3D_openusd/matrix3d_output_full/batch/photorealistic/index_0534 與其 geom_optim/output/cameras.json。首次啟動可能編譯 shader 數分鐘。
2. 關閉擋住畫面的浮動工具，保留原 Viewport。從 Window → Ellipse Calibration 開啟面板。確認世界上方向後按對應按鈕。示範選 -Y，U 為 +X，V 為 +Z。stage metadata 的 Y 軸標記不能決定正負方向。只使用 scene units。
3. 將編輯窗放在原視窗旁。空拍俯視只在環繞高度的平面等比例，其他高度有透視誤差。Switch view 可切正投影，實測此 RTX 組合可能只顯示黑底和標記。Reframe 置中縮放，Zoom out 擴大視野。
4. 拖曳青色中心與半軸、粉色旋轉點，或編輯數值並按 Enter。藍色是初始相機，金色是首幀，白色是目前相機。初始值為可調範例。Heading 與 Phase 皆以度表示，正向由 U 轉往 V，Direction 填 1 或 -1。交換軸會補償 Phase。等角採樣，沒有固定線速度或進場段。
5. Play、Pause 或拖動時間軸。手動導航後按 Preview 回到同一幀。Initial 查看載景相機。預設 15 fps、300 幀，末幀時間 19.933 秒，影片長 20 秒。
6. 指定 Output folder，Save 寫入獨立的場景名稱加 .ellipse-calibration.v1.json。再次按 Save 確認覆蓋。Load 從第 0 幀暫停。僅檔案改址時可用 Rebind。匹配失敗後重新載入正確設定，或退出重開。Export 寫同名 .mp4，現有影片不覆蓋。Cancel 中止，Exit 回復原相機並解除 Recorder 鎖定。輸出前留足暫存逐幀 PNG 的空間。
7. 限制為 64 KiB JSON、2–3600 幀、1–120 fps、水平 FOV 1–175 度、偶數解析度 64×64 至 3840×2160，半軸至少 0.000001。僅支援本機自包含封裝，請勿使用外部依賴或在開啟時替換來源。

## CPU 測試

```bash
E=source/extensions/nycu.ellipse_calibration
PYTHONPATH=$E python3 -m unittest discover -s "$E/tests" -v
python3 -m unittest discover -s source/extensions/scene_recorder/scene_recorder/tests -v
```

## 真實 Kit 回歸測試

只在專用測試執行個體使用。此腳本開啟指定的本機場景並在測試後退出，會執行數值修改、定位、存讀、取消、短片匯出與舊 Recorder 錄製／回放。確認輸出含 ELLIPSE SMOKE PASS。

```bash
export KIT_RELEASE=/mnt/gen5_SSD/pierce/kit-app-template/_build/linux-x86_64/release
export ELLIPSE_SMOKE_USDZ=/mnt/gen5_SSD/pierce/E3DQA_dataset/Matrix-3D_openusd/matrix3d_output_full/batch/photorealistic/index_0534/generated_3dgs_opt.usdz
./run_ellipse_viewer.sh --/app/settings/persistent=false --/app/file/ignoreUnsavedOnExit=true --exec "$PWD/tools/ellipse_viewer_smoke.py"
```

## 走訪軌跡

在左側觀察視窗按住滑鼠右鍵搭配 WASD 移動。右側橘線記錄手動走訪，淺橘線記錄播放走過的路，白點與短線標示目前相機的水平位置及朝向。青色橢圓仍是可編輯的探索界。切到 Initial、Preview、拖動時間軸或修改橢圓時，軌跡會分段，避免將跳轉誤畫成移動。軌跡以世界水平面投影，垂直升降不增加水平路程。

取消勾選 Walk trail 只隱藏軌跡，Clear trail 清除歷史。兩種軌跡各保留最近 2048 個取樣點，關閉模式或切換場景後重置。軌跡只顯示於編輯窗，不寫入校準 JSON 或匯出的相機影片。

## 由走訪範圍擬合橢圓

開啟校準後，左側顯示載景時修正過的初始相機。右側白點在藍點中央，金色標記仍代表環繞首幀。此時時間軸的 0 代表待預覽的影格。按 Preview 或 Play 才會切換到路線預覽，按 Initial 可回到藍點。Load 仍會依設定檔回到暫停的路線第 0 幀。

1. 從初始位置自由走訪，探索想涵蓋的區域。可轉彎、返回或交叉，不必沿邊界走完一圈。要重新採樣時按 Clear trail。
2. 按 Fit walk，用當前場景最近 2048 個手動水平取樣點的凸包近似求最小面積包圍橢圓，補足涵蓋所有點所需的尺度後，半軸再放大 3%。不採用播放、跳轉或匯出路徑。過窄或共線會提示再轉彎，接近圓形則保留原角度。
3. 工具保留相機高度、Phase、方向、時間軸和輸出設定，暫停並預覽擬合後路徑。可拖動中心、半軸及旋轉點，或輸入數字微調。Undo fit 可還原上次擬合前的中心、半軸和角度。按 Save 儲存最終橢圓。
4. 擬合會納入離群位置。若誤走太遠，可清除重走或手動縮小。這是走訪範圍的近似，未判斷障礙物或可通行性。

## 匯入同場景的 MOS 走訪軌跡

1. 在右側編輯窗按 **MOS tracks**，貼上 Pilot 正式結果根目錄或單一 session 目錄，按 **Import**。可在啟動 Viewer 前設定 `PILOT_FORMAL_DIR` 預填路徑。只選結果資料夾，工具會遞迴讀取其 JSON。
2. 只接受正式互動題，asset 解析後的絕對路徑須與目前 USDZ 相同。若搬過檔案或使用不同掛載點，請先確認路徑。相同 session_id 與 item 只載入一次。skipped 包含其他場景、練習、影片或重複紀錄，invalid 包含損壞或座標格式不符的紀錄。成功匯入會取代舊清單，零筆匹配則保留原清單。
3. 每次匯入依受試者代碼分配暫時的 P 編號，每筆走訪有自己的 Track 編號和顏色。**Show** 立即切換右側疊圖，**Fit** 決定下次按 **Fit selected** 會使用哪些軌跡。兩欄各自獨立，預設全選。軌跡超出視野時可按 Zoom out。關閉清單仍保留疊圖，Clear MOS 清除匯入資料。Fit walk 和 Clear trail 仍只操作原本的走訪與預覽功能。
4. 擬合沿用 3% 邊距，可拖曳控制點或輸入數值微調，Undo fit 回到擬合前。長軌跡僅在繪圖時抽稀，擬合使用全部選取樣本的凸包，不排除離群點。儲存的校準 JSON 與匯出影片不包含受試者資料或軌跡疊圖。

支援目前 Pilot 的 usd-camera-world-v1、Y up、相同 meters_per_unit。依 pilot_practice.open_scene 還原 /World 的 X 軸 180 度旋轉，再套用 Viewer 的 /World 變換並投影至所選水平面。請使用實驗時的同一版本場景，Pilot 紀錄未提供資產雜湊，無法辨認同路徑被替換的資產。
