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
6. 指定 Output folder，Save 寫入獨立的場景名稱加 .ellipse-calibration.v1.json（n ≠ 2 時為 v2）。再次按 Save 確認覆蓋。Load 從第 0 幀暫停。僅檔案改址時可用 Rebind。匹配失敗後重新載入正確設定，或退出重開。Export 寫同名 .mp4，現有影片不覆蓋。Cancel 中止，Exit 回復原相機並解除 Recorder 鎖定。輸出前留足暫存逐幀 PNG 的空間。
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

## 室內俯視與 Robust Fit

- **Indoor** 預設開啟。**View height** 是右側相機到走訪平面的距離，預設 1.5，可調 0.25–6 個場景單位。若天花板仍擋住鏡頭，請降低數值。取消 Indoor 會回到原本的高空模式。**Orbit height** 才是左側環繞路線的高度。
- 相機距離改變時自動換算焦距，讓走訪平面的比例和疊圖一致。地板、檯面等不同高度仍有透視偏差。高度只影響本次編輯視圖，不會改變走訪座標或匯出相機。
- 原來的 **Fit selected** 和 **Fit walk** 仍包住全部位置。若少量遠端點撐大範圍，可調整 **Robust keep %**（90–99，預設 95），再按 MOS 面板的 **Robust fit** 或手動走訪的 **Robust walk**。至少需要 20 個不同的水平位置。Show 和 Fit 仍然獨立，Undo fit 可復原。
- 實驗算法先對每條軌跡的相同位置去重，讓每位受試者有同樣總權重，受試者內各筆選取紀錄平分權重，各紀錄內的位置再平分。從座標加權中位數附近開始，反覆估計加權中心與共變異矩陣，依馬氏距離選取最靠近中心的指定權重（最多 16 輪）。再對留下的位置套用所選形狀及 3% 半軸邊距。
- **weighted coverage** 表示剛擬合完成時，含邊距的探索界實際涵蓋多少位置權重。保留 95% 不代表必定排除 5% 的原始影格。原始軌跡全部保留。真正的邊界也可能被排除，若偏離路段很多則仍可能撐大範圍。請比較兩種結果並手動微調。Save 只存最後的形狀與原有校準設定，不存選取名單、權重或模式。

## 形狀與 n

在右側頂端選取形狀，再用 **Fit selected**、**Robust fit**、**Fit walk** 或 **Robust walk** 擬合。Area 顯示含邊距的面積，單位為場景單位的平方。

- **Ellipse** 固定 n = 2，沿用原本的橢圓演算法。
- **Superellipse** 從一般橢圓切換時先用 n = 4。拖動 n 滑桿會直接進入手調模式，中心、半軸和角度維持不變。若要重新包住軌跡，調好 n 後再按擬合。
- **Auto** 在下一次擬合比較 14 個 n 值（1、1.25、1.5、1.75、1.8、1.9、2、2.25、2.5、3、4、5、6、8），以相同位置、相同 3% 半軸邊距選面積最小者。Robust 只在搜尋前篩選一次。Undo fit 可還原上次擬合前的幾何與 n。
- 在中心化並轉正的座標下，探索界為 |x/a|ⁿ + |y/b|ⁿ ≤ 1。n = 1 是菱形，n 越大越接近圓角矩形。非橢圓候選從不同角度的包圍盒及橢圓起步，以局部搜尋調整中心、方向與軸比，再由最遠凸包頂點決定尺度。結果為近似解，無法呈現 L 形凹角，也不代表相機不會穿牆。
- n = 2 沿用 v1。其他 n 寫入獨立的 v2 JSON，取樣器為 superellipse_orbit_v2。預覽和輸出將原本的 (cos t, sin t) 除以其 Lⁿ 範數，再套用半軸、旋轉和平移。Load 優先使用目前 n 對應的檔案，找不到時才讀另一版。重載會還原最終形狀，Auto 搜尋設定不會存入檔案。
