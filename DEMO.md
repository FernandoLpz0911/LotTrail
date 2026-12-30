# Trying the demo

Three shifts keep the same production log in three different layouts, and a buyer writes in about a bad lot. These steps load the logs and answer the buyer.

Start with `scripts/demo.sh --mock` (saved Granite answers, no network) or `scripts/demo.sh` (real Granite). Either one empties `data/` first. Then run `cd frontend && npm run dev` and open the app in a new browser tab, because a reload brings back the last screen. With the Docker image from the README, just open http://localhost:8000.

1. Drop `fixtures/shift1_log.csv` on the Files screen. It asks three questions: Ref is the lot number, pick the right time column, and Press 3 and P3 are the same machine.
2. Drop `fixtures/shift2_export.csv` and `fixtures/shift3.xlsx`. Both have different headers, but the app recognizes them and asks nothing.
3. Open See the file on shift 2. The title row is skipped, and one row is held back because its time can't be read. Type a time for it, or leave it.
4. On Find a record, paste the text of `fixtures/buyer_message.txt`. The app finds lot 4417 (part B-220, burrs), shows its history and the timeline on Press 3, and lists 8 other lots worth checking out of 140 that week. A draft reply is below.
5. You can also turn on Shop-floor mode, or filter All records to Press 3.

`fixtures/piade_machine_sample.csv` is a real machine export with no lot numbers. The app asks which column is the lot, and if you choose None of these it holds the rows instead of making a number up. [fixtures/NOTE.md](fixtures/NOTE.md) says where the data comes from.
