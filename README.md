# wms_custom：電商訂單匯入 ERPNext

這是 ERPNext 的自訂 app。ERPNext 是用 Frappe 框架寫的開源 ERP。這個 app 把蝦皮、MOMO、PChome 的訂單轉成 ERPNext 的銷售訂單，並在送出時把庫存先保留下來。做的時候特別注意兩件事：同一張平台訂單不能重複建立，兩個人同時送出時也不能賣超過庫存。

> **狀態**：MVP 做到 M4.6 先暫停。平台 API 還沒有申請；`ABC123` 和 `abc123` 算不算同一張訂單，要等平台的正式文件才能決定，所以這一項標為 BLOCKED（卡住，等外部資料）。

## 解決什麼問題

小型電商常同時在 3 個平台賣東西，但每個平台的訂單格式和商品編號都不一樣。人工把訂單抄進 ERP，容易打錯、重複建單，庫存也會對不上。

## 怎麼做的

```mermaid
flowchart LR
  A["平台訂單<br>External Order"] -->|"商品對照<br>Platform Mapping"| B["對應到 ERPNext 料號"]
  B -->|"平台設定<br>Platform Configuration"| C["草稿銷售訂單"]
  C -->|"送出 API<br>鎖定庫存、檢查數量"| D["正式銷售訂單<br>庫存已保留"]
```

| 元件 | 做什麼 |
|---|---|
| `External Order`、`External Order Line` | 存平台送來的原始訂單；「平台＋訂單編號」必填，設定後不能改 |
| `Platform Mapping` | 平台商品和規格 → ERPNext 料號；找不到或對到不只一個都會擋下 |
| `Platform Configuration` | 每個平台要用哪個客戶、公司、倉庫和價目表 |
| `services/sales_order_service.py` | 建立草稿銷售訂單；同一張訂單重複呼叫，會拿到同一張單，不會重建 |
| `services/sales_order_submit_service.py` | 送出前先鎖定訂單和庫存；庫存不夠就記下原因，整張單都不送出 |
| `api.py` | `POST submit_external_order_sales_order`：要登入，也要有寫入權限；遇到資料庫死結時，回傳「可以重試」的錯誤 |

設計原則：不改 ERPNext 和 Frappe 的核心程式，庫存一律走 ERPNext 原本的交易流程。

## 怎麼驗證

- **測試**：10 個測試檔，包含 39 個單元測試，以及 10 組用 `bench execute` 執行的情境測試。涵蓋重複訂單、交易失敗後回復原狀、兩個連線同時送出、鎖定的邊界情況和權限。
- **之前的結果**：依開發紀錄，M4.5 的交易、鎖庫存、回復原狀、保留庫存、重複呼叫、權限，都在本機 ERPNext 上驗證過；M4.6 的離線測試 9/9 PASS。
- **這次沒有重跑**：測試要在 ERPNext 開發環境（Docker）裡跑。真的資料庫併發測試和 GitHub CI 都還沒跑過（NOT TESTED）。
- 每一項結果都標成 PASS、NOT TESTED 或 BLOCKED，並寫明是在哪個環境驗證的，詳見 [`docs/CURRENT_STATUS.md`](docs/CURRENT_STATUS.md)。

## 文件

| 檔案 | 內容 |
|---|---|
| [`docs/CURRENT_STATUS.md`](docs/CURRENT_STATUS.md) | 目前進度、卡在哪裡、下一步（英文） |
| [`docs/handoffs/2026-10-13-readme-m46-archive.md`](docs/handoffs/2026-10-13-readme-m46-archive.md) | M4.6 完整的交接與證據紀錄（英文） |
| [`AGENTS.md`](AGENTS.md) | 給 AI 開發助理的工程規則 |

## 安裝

需要 Frappe bench 和 ERPNext v16：

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/a65041230/wms_custom.git --branch main
bench --site <site-name> install-app wms_custom
```

開發時用 pre-commit 檢查格式（ruff、eslint、prettier、pyupgrade）：

```bash
cd apps/wms_custom
pre-commit install
```

## AI 協助說明

| 部分 | 誰做的 |
|---|---|
| 需求、平台訂單流程、要驗證的情境、每個階段的決定 | 作者 |
| 程式、測試、文件 | 和 AI 程式助理協作完成 |

## 我做的

（留給作者填寫）

## 授權

MIT，見 [`license.txt`](license.txt)。
