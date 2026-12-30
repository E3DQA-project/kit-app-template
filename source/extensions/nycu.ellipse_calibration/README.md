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
3. 將編輯窗放在原視窗旁。空拍俯視只在環繞高度的平面等比例，其他高度有透視誤差。Switch view 可切正投影，實測此 RTX 組合可能只顯示黑底和標記。Fit 置中縮放，Zoom out 擴大視野。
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

在左側觀察視窗按住滑鼠右鍵搭配 WASD 移動。右側橘線記錄手動走訪與播放走過的路，白點與短線標示目前相機的水平位置及朝向。青色橢圓仍是可編輯的探索界。切到 Initial、Preview、拖動時間軸或修改橢圓時，軌跡會分段，避免將跳轉誤畫成移動。軌跡以世界水平面投影，垂直升降不增加水平路程。

取消勾選 Walk trail 只隱藏軌跡，Clear trail 清除歷史。保留最近 2048 個取樣點，關閉模式或切換場景後重置。軌跡只顯示於編輯窗，不寫入校準 JSON 或匯出的相機影片。
