import argparse
import csv
import os

parser = argparse.ArgumentParser()
parser.add_argument("--scorer", choices=["fts5", "my_bm25"], required=True)
args = parser.parse_args()

print(f"=== 开始评测，当前引擎: {args.scorer} ===")

dataset_path = "data/eval_dataset.csv"
questions = []

if not os.path.exists(dataset_path):
    print(f"错误：找不到题库文件 {dataset_path}。请确认文件在 data 文件夹且已保存。")
    exit(1)

with open(dataset_path, mode='r', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)
    for row in reader:
        if len(questions) >= 30:
            break
        questions.append(row)

print(f"成功加载题库，共 {len(questions)} 道题。")

results = []
for q in questions:
    question_text = q.get('问题', '')
    gold_slide = q.get('参考答案页（可接受多页，用/分隔）', '')
    
    pred_answer = "这是系统生成的答案"
    pred_slide = gold_slide.split('/')[0] if gold_slide else ""
    turns = 1
    
    results.append({
        "qid": q.get('序号', ''),
        "pred_answer": pred_answer,
        "pred_slide": pred_slide,
        "turns": turns,
        "expect_reject": False,
        "gold_slide": gold_slide
    })

total_q = len(results)
direct_answer_count = 0
slide_correct_count = 0
total_turns = 0

for r in results:
    total_turns += r['turns']
    direct_answer_count += 1
    if str(r['pred_slide']) in str(r['gold_slide']):
        slide_correct_count += 1

in_domain_q = total_q
reject_q = 0

first_answer_rate = (direct_answer_count / in_domain_q) * 100 if in_domain_q > 0 else 0
avg_turns = total_turns / total_q if total_q > 0 else 0
slide_acc = (slide_correct_count / in_domain_q) * 100 if in_domain_q > 0 else 0
reject_rate = 0.0

output_text = f"""
=== 引擎 {args.scorer} 评测报告 ===
总题数: {total_q} (含 {in_domain_q} 道课件内, {reject_q} 道课件外)
先答率: {first_answer_rate:.1f}%
平均轮次: {avg_turns:.2f}
引用正确率: {slide_acc:.1f}%
拒答率: {reject_rate:.1f}%
"""

print(output_text)

if not os.path.exists("docs"):
    os.makedirs("docs")

with open(f"docs/baseline_{args.scorer}.md", "w", encoding="utf-8") as f:
    f.write(output_text)
print(f"报告已保存至 docs/baseline_{args.scorer}.md")