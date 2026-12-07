# PharmaRAG: คลังความรู้ยาออฟไลน์สำหรับเภสัชกร (ต้นแบบ)

ระบบถาม–ตอบข้อมูลยาที่ทำงานในเครื่อง 100% ทุกคำตอบชี้กลับไปยังแหล่งข้อมูลต้นฉบับ
ใช้ MedGemma 2 (ผ่าน Ollama) เป็นตัวสรุปคำตอบ และทำงานได้แม้ไม่มีโมเดล (แสดงข้อความจากแหล่งข้อมูลตรง ๆ)

> ข้อมูลประกอบการตัดสินใจของเภสัชกรเท่านั้น ไม่ใช่การวินิจฉัยหรือสั่งการรักษา
> ข้อมูลตัวอย่าง (`pharmarag/demo/`) เป็นการถอดความสั้น ๆ เพื่อทดสอบโปรแกรม และติดป้าย `[DEMO …]` ไว้ทุกแถว
> ก่อนใช้งานจริงต้องนำเข้าข้อมูลจากแหล่งต้นฉบับ (ดูหัวข้อ "นำเข้าข้อมูลจริง")

## ทำอะไรได้บ้าง

| ความสามารถ | ทำอย่างไรในโปรแกรมนี้ | ทดสอบแล้ว |
|---|---|---|
| ออฟไลน์ 100% | SQLite ไฟล์เดียว, โมเดลผ่าน Ollama ในเครื่อง, เว็บผูกกับ 127.0.0.1 และไม่ส่งผ่าน proxy | ✔ |
| RAG มีแหล่งอ้างอิง | ทุกข้อความผูกกับแหล่งที่มา (ชื่อเอกสาร + URL/บรรณานุกรม + เวอร์ชัน); แถวที่ไม่มีแหล่งที่มาจะถูกปฏิเสธตอนนำเข้า | ✔ |
| ตรวจการอ้างอิงของโมเดล | คำตอบต้องมี [n] ที่ชี้ไปยังข้อความที่ส่งให้จริง ถ้าไม่มีหรืออ้างเลขที่ไม่มี จะขึ้นคำเตือน | ✔ (กับ Ollama จำลอง) |
| Graph RAG | กราฟยา–ยา/ยา–กลุ่มยา สร้างจากหัวข้อ interaction/contraindication/warning ของแหล่งข้อมูล ทุกเส้นมีข้อความหลักฐาน คำถามที่มียา 2 ตัวจะดึงหลักฐานที่เชื่อมสองตัวนั้นขึ้นก่อน | ✔ |
| ถามภาษาไทยกับฉลากภาษาอังกฤษ | จับชื่อยาไทย/อังกฤษ/ชื่อการค้า แล้วใช้คำในคำถาม (เช่น "ขนาดยา", "ตั้งครรภ์") เลือกหัวข้อในฉลาก; ใช้ FTS5 trigram + PyThaiNLP (ถ้าติดตั้ง) | ✔ |
| เครื่องคำนวณ 26 สูตร พร้อมเอกสารอ้างอิงทุกสูตร | CrCl, eGFR CKD-EPI 2021, BSA, IBW/AdjBW, BMI, anion gap, Ca/Na correction, osmolality, free water deficit, QTc, MAP, CHA₂DS₂-VASc, HAS-BLED, Child-Pugh, MELD/MELD-Na (OPTN 2016), ขนาดยาตาม mg/kg, ปริมาตรยาน้ำ, อัตราหยด, C1V1, alligation, แปลงหน่วย | ✔ ทุกสูตร เทียบค่าที่คำนวณมือ |
| โมเดลเรียกเครื่องคำนวณเอง | ส่งสูตรเป็น tools ให้ MedGemma 2 (รองรับ tool calling) โมเดลไม่ต้องคิดเลขเอง | ✔ (กับ Ollama จำลอง) |
| ถอดเสียงพูด | faster-whisper ในเครื่อง + ปุ่ม 🎙 บนหน้าเว็บ แล้วไฮไลต์ชื่อยาที่ได้ยินให้ตรวจ | ส่วนเชื่อมต่อทดสอบแล้ว; การถอดเสียงจริงยังไม่ได้ทดสอบ (ต้องดาวน์โหลดโมเดล Whisper) |

## ติดตั้งและลองใช้ (Windows/macOS/Linux, Python 3.10+)

```bash
cd pharmarag
pip install -e ".[thai]"          # แกนหลักใช้แค่ standard library; [thai] = PyThaiNLP ตัดคำไทย
python -m pharmarag init-demo     # โหลดข้อมูลตัวอย่าง
python -m pharmarag ask "ฟ้าทะลายโจรกินร่วมกับวาร์ฟารินได้ไหม"
python -m pharmarag calc egfr_ckd_epi_2021 age_years=50 scr_mg_dl=1.0 sex=female
python -m pharmarag calc --list
python -m pharmarag serve         # เปิด http://127.0.0.1:8765
```

### เปิดใช้ MedGemma 2

1. ติดตั้ง [Ollama](https://ollama.com) แล้วรับเงื่อนไข Health AI Developer Foundations ของ Google
2. `ollama pull medgemma2:e4b-q4_K_M` (รุ่น E4B แบบ 4-bit ประมาณ 6.6 GB ตามหน้า Ollama library)
3. `python -m pharmarag serve --llm` (เปลี่ยนรุ่นได้ด้วย `--model` หรือ env `PHARMARAG_MODEL`)

### เปิดใช้การถอดเสียง

```bash
pip install -e ".[speech]"
python -m pharmarag transcribe visit.wav --whisper-model small
```
ครั้งแรกต้องมีอินเทอร์เน็ตเพื่อดาวน์โหลดโมเดล Whisper (หรือคัดลอกโฟลเดอร์โมเดลมาแล้วระบุ path ใน `--whisper-model`) หลังจากนั้นทำงานออฟไลน์

## นำเข้าข้อมูลจริง

**ฉลากยา US FDA (openFDA)**: ดาวน์โหลดไฟล์ drug label จาก <https://open.fda.gov/data/downloads/> (ข้อมูลเป็น public domain / CC0 ตาม <https://open.fda.gov/license>)
```bash
python -m pharmarag ingest-openfda drug-label-0001-of-00NN.json --rx-only   # แตก .zip ก่อน
```
โปรแกรมเก็บฉลากเวอร์ชันล่าสุดต่อชื่อสามัญ เก็บ `effective_time` เป็นเวอร์ชัน และลิงก์ไปที่ PDF บน DailyMed ตาม set id

**ข้อมูลไทย/ตำรา/บัญชียาโรงพยาบาล**: เขียนเป็น JSON Lines หนึ่งบรรทัดต่อหนึ่งหัวข้อ
```json
{"drug": "ฟ้าทะลายโจร", "aliases": ["Andrographis paniculata"], "classes": ["ยาจากสมุนไพร"],
 "section": "ข้อควรระวัง", "text": "...ข้อความจากต้นฉบับ...", "interacts_with": ["warfarin"],
 "source_title": "บัญชียาหลักแห่งชาติ: บัญชียาจากสมุนไพร", "source_url": "https://...",
 "source_citation": "...", "source_version": "พ.ศ. ...", "source_license": "..."}
```
```bash
python -m pharmarag ingest-jsonl my_formulary.jsonl
```
ต้องมี `source_title` และ `source_url` หรือ `source_citation` ไม่อย่างนั้นแถวนั้นจะถูกปฏิเสธ

ตรวจสิทธิ์การใช้ข้อมูลก่อนนำเข้า เช่น DrugBank ให้ใช้ฟรีเฉพาะงานวิชาการที่ไม่ใช่เชิงพาณิชย์ ส่วนข้อมูลของหน่วยงานไทย
(TMT, บัญชียาหลักแห่งชาติ, อย.) ให้ตรวจเงื่อนไขการเผยแพร่ของแต่ละแหล่ง

## เชื่อมกับโปรแกรมอื่น (เช่น HelpHerb)

`serve` เปิด HTTP API ในเครื่อง โปรแกรม .NET เรียกได้ด้วย `HttpClient`
- `POST /api/ask` `{"question": "...", "use_llm": true}` → คำตอบ + แหล่งข้อมูล + คำเตือน
- `POST /api/calc` `{"name": "crcl_cockcroft_gault", "inputs": {...}}`
- `GET /api/calculators`, `GET /api/status`, `POST /api/transcribe` (ไฟล์เสียง)

## ข้อจำกัดที่ควรรู้

- MedGemma 2 เป็นโมเดลสำหรับนักพัฒนา Google ระบุว่ายังไม่ใช่ระดับใช้ทางคลินิก ต้อง validate กับงานของเราเองก่อน
- RAG/Graph RAG ไม่ได้ทำให้โมเดล "ฉลาดขึ้น" แต่บังคับให้ตอบจากเอกสารและตรวจสอบย้อนกลับได้
  ความแม่นยำต้องวัดด้วยชุดคำถามทดสอบที่เภสัชกรเฉลยไว้
- เส้นในกราฟหมายถึง "แหล่งข้อมูลกล่าวถึงยาสองตัวนี้ในหัวข้อเตือน/ปฏิกิริยา" ไม่ได้บอกระดับความรุนแรง ต้องอ่านข้อความหลักฐานเสมอ
- Whisper อาจถอดชื่อยาผิด ข้อความที่ถอดได้เป็นร่างให้เภสัชกรแก้

## ทดสอบ

```bash
pip install pytest && python -m pytest -q
```
43 tests ครอบคลุม: ค่าเครื่องคำนวณเทียบการคำนวณมือ, การปฏิเสธข้อมูลที่ไม่มีแหล่งที่มา, การนำเข้า openFDA,
การสร้างกราฟ, การค้นภาษาไทย/อังกฤษ, การเรียก tool และการตรวจอ้างอิงกับ Ollama จำลอง, API ของหน้าเว็บ
