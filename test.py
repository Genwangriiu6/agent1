from flask import Flask, request, jsonify, session
from flask_cors import CORS
import sqlite3
import requests
import time
import json
import hashlib
import secrets

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
CORS(app, supports_credentials=True)


def init_db():
    """初始化医疗知识库数据库"""
    conn = sqlite3.connect('medical.db')
    c = conn.cursor()

    c.execute("""CREATE TABLE IF NOT EXISTS diseases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, symptoms TEXT, suggestion TEXT, risk_level TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS health_tips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT, title TEXT, content TEXT
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS chat_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_input TEXT, bot_reply TEXT, intent TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")

    disease_data = [
        ("感冒", "发热、咳嗽、流鼻涕、乏力", "多喝水，注意休息，体温超过38.5°C建议就医", "低"),
        ("急性肠胃炎", "腹痛、腹泻、呕吐、恶心", "清淡饮食，补充电解质，严重脱水请立即就医", "中"),
        ("高血压急症", "剧烈头痛、呕吐、视物模糊、血压骤升", "立即卧床休息，拨打120，避免活动", "高"),
        ("糖尿病", "多饮、多食、多尿、体重减轻", "控制饮食，规律运动，定期监测血糖", "中"),
        ("肺炎", "高热、咳嗽、咳痰、呼吸困难", "及时就医，遵医嘱使用抗生素", "高")
    ]
    c.executemany("INSERT OR IGNORE INTO diseases (name, symptoms, suggestion, risk_level) VALUES (?, ?, ?, ?)",
                  disease_data)

    tip_data = [
        ("日常保健", "充足睡眠", "建议每天保证7-8小时的睡眠时间，有助于身体恢复和免疫力提升。"),
        ("日常保健", "均衡饮食", "多吃蔬菜水果，减少油腻和高糖食物的摄入。"),
        ("日常保健", "适度运动", "每周进行至少150分钟的中等强度有氧运动。"),
        ("用药安全", "遵医嘱用药", "严格按照医生的建议服用药物，不要自行增减剂量。"),
        ("用药安全", "药物存放", "将药物放在儿童接触不到的地方，定期检查有效期。")
    ]
    c.executemany("INSERT OR IGNORE INTO health_tips (category, title, content) VALUES (?, ?, ?)", tip_data)

    conn.commit()
    conn.close()


init_db()

OLLAMA_API = "http://localhost:11434/api/generate"
MODEL_NAME = "qwen3:8b"
TIMEOUT_SECONDS = 60


def check_ollama_status():
    try:
        response = requests.get("http://localhost:11434/api/tags", timeout=5)
        return response.status_code == 200
    except Exception:
        return False


def call_ollama(prompt, max_retries=2):
    for attempt in range(max_retries):
        try:
            response = requests.post(
                OLLAMA_API,
                json={
                    "model": MODEL_NAME,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.7, "max_tokens": 512}
                },
                timeout=TIMEOUT_SECONDS
            )
            if response.status_code == 200:
                return response.json().get("response", "")
            elif response.status_code == 500:
                time.sleep(5)
                continue
        except requests.exceptions.Timeout:
            print(f"模型调用超时，第{attempt + 1}次尝试")
            time.sleep(2)
        except Exception as e:
            print(f"模型调用失败: {e}")
            return None
    return None


def intention_recognition(user_input):
    prompt = f"""
你是一个医疗对话系统的意图识别器，用户输入：{user_input}

请只返回一个意图类型，可选值：
- symptom_consult（用户描述症状，咨询可能疾病）
- disease_query（用户询问已知疾病的信息）
- emergency（用户描述紧急症状，需风险评估）
- tool_bmi（用户想计算BMI指数）
- tool_health_tip（用户想获取健康建议）
- unknown（无法识别意图）

仅返回关键词，不要额外解释。
"""
    intent = call_ollama(prompt)
    return intent.strip() if intent else "unknown"


def slot_filling(user_input, intent):
    prompt = f"""
从用户输入中提取关键医疗信息：
用户输入：{user_input}
意图类型：{intent}

请以JSON格式返回提取的信息，例如：
{{"symptoms": "发热咳嗽", "disease": "感冒", "duration": "3天"}}
只返回JSON，不要其他内容。
"""
    result = call_ollama(prompt)
    try:
        return json.loads(result) if result else {}
    except:
        return {}


class BMICalculator:
    @staticmethod
    def calculate(height_cm, weight_kg):
        try:
            height_m = height_cm / 100
            bmi = weight_kg / (height_m ** 2)
            bmi = round(bmi, 1)
            if bmi < 18.5:
                category = "偏瘦"
                suggestion = "您的体重偏轻，建议适当增加营养摄入，均衡饮食，适度进行力量训练。"
            elif 18.5 <= bmi < 24:
                category = "正常"
                suggestion = "您的体重在正常范围内，请继续保持健康的生活方式！"
            elif 24 <= bmi < 28:
                category = "超重"
                suggestion = "您的体重略微超标，建议控制饮食，增加运动量，保持健康体重。"
            else:
                category = "肥胖"
                suggestion = "您的体重超标较多，建议咨询医生制定合理的减重计划。"
            return {
                "success": True,
                "bmi": bmi,
                "category": category,
                "suggestion": suggestion,
                "range_info": "BMI范围: 偏瘦<18.5, 正常18.5-24, 超重24-28, 肥胖≥28"
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def execute(user_input):
        result = call_ollama(f"""
从用户输入中提取身高(cm)和体重(kg)，格式：身高 体重
用户输入: {user_input}
仅返回两个数字，用空格分隔。
""")
        try:
            parts = result.strip().split()
            height = float(parts[0])
            weight = float(parts[1])
            return BMICalculator.calculate(height, weight)
        except:
            return {"success": False, "error": "无法识别身高体重信息"}


class HealthTipGenerator:
    @staticmethod
    def get_tips(category=None):
        conn = sqlite3.connect('medical.db')
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        if category:
            c.execute('SELECT * FROM health_tips WHERE category LIKE ?', (f'%{category}%',))
        else:
            c.execute('SELECT * FROM health_tips ORDER BY RANDOM() LIMIT 3')
        result = [dict(row) for row in c.fetchall()]
        conn.close()
        return result

    @staticmethod
    def generate_personalized_tip(user_input):
        category = call_ollama(f"""
分析用户的健康需求，判断用户可能感兴趣的健康主题。
用户输入：{user_input}
仅返回一个主题关键词。
""")
        category = category.strip() if category else "日常保健"
        tips = HealthTipGenerator.get_tips(category)
        if tips:
            tip_text = "\n".join([f"- {tip['title']}: {tip['content']}" for tip in tips])
            reply = call_ollama(f"""
根据以下健康建议，结合用户输入生成友好的回复：
用户输入：{user_input}
健康建议：{tip_text}
用自然、友好的语言表达。
""")
            return {"success": True, "reply": reply.strip() if reply else tip_text, "tips": tips}
        else:
            return {"success": True, "reply": "建议保持均衡饮食、规律作息和适度运动。", "tips": []}


def query_knowledge(symptoms=None, disease=None):
    conn = sqlite3.connect('medical.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    if disease:
        c.execute('SELECT * FROM diseases WHERE name LIKE ?', (f'%{disease}%',))
    elif symptoms:
        c.execute('SELECT * FROM diseases WHERE symptoms LIKE ?', (f'%{symptoms}%',))
    else:
        return []
    result = [dict(row) for row in c.fetchall()]
    conn.close()
    return result


def risk_assessment(risk_level):
    if risk_level == "高":
        return "⚠️ 高风险提示：请立即就医！"
    elif risk_level == "中":
        return "⚠️ 中风险提示：建议尽快前往医院就诊。"
    else:
        return "ℹ️ 低风险提示：可先居家护理观察。"


def save_chat_history(user_input, bot_reply, intent):
    try:
        conn = sqlite3.connect('medical.db')
        c = conn.cursor()
        c.execute('INSERT INTO chat_history (user_input, bot_reply, intent) VALUES (?, ?, ?)',
                  (user_input, bot_reply, intent))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"保存对话历史失败：{e}")


@app.route('/api/chat', methods=['POST'])
def chat():
    start_time = time.time()
    data = request.get_json()
    user_input = data.get('message', "").strip()

    if not user_input:
        return jsonify({'reply': "请输入您的问题。"}), 400

    if not check_ollama_status():
        return jsonify({'reply': "服务连接失败！", "error": "ollama_not_running"}), 503

    try:
        intent = intention_recognition(user_input)
        print(f"识别意图: {intent}")

        if intent == "tool_bmi":
            bmi_result = BMICalculator.execute(user_input)
            if bmi_result["success"]:
                reply = f"📊 您的BMI指数为 **{bmi_result['bmi']}**，属于 **{bmi_result['category']}** 范围。\n\n💡 {bmi_result['suggestion']}"
            else:
                reply = bmi_result.get("error", "BMI计算失败")
            save_chat_history(user_input, reply, intent)
            return jsonify({"intent": intent, "reply": reply})

        if intent == "tool_health_tip":
            tip_result = HealthTipGenerator.generate_personalized_tip(user_input)
            save_chat_history(user_input, tip_result["reply"], intent)
            return jsonify({"intent": intent, "reply": tip_result["reply"]})

        slots = slot_filling(user_input, intent)
        knowledge = []

        if intent == "symptom_consult" and "symptoms" in slots:
            knowledge = query_knowledge(symptoms=slots["symptoms"])
        elif intent == "disease_query" and "disease" in slots:
            knowledge = query_knowledge(disease=slots["disease"])

        if knowledge:
            risk_tip = risk_assessment(knowledge[0].get('risk_level', '低'))
            prompt = f"""
你是一个专业的医疗咨询助手，根据以下信息回答用户问题：
用户输入: {user_input}
知识库信息: {knowledge}
风险提示: {risk_tip}
请用通俗易懂的语言回复用户。
"""
            model_reply = call_ollama(prompt)
            final_reply = model_reply if model_reply else f"📚 {knowledge[0].get('suggestion', '')}\n\n{risk_tip}"
        else:
            final_reply = "抱歉，我暂时无法回答这个问题。请尝试描述更具体的症状。"

        save_chat_history(user_input, final_reply, intent)
        return jsonify({"intent": intent, "reply": final_reply, "response_time": time.time() - start_time})

    except Exception as e:
        return jsonify({"reply": f"服务处理异常：{str(e)}"}), 500


@app.route('/api/history', methods=['GET'])
def get_history():
    conn = sqlite3.connect('medical.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('SELECT * FROM chat_history ORDER BY created_at DESC LIMIT 20')
    result = [dict(row) for row in c.fetchall()]
    conn.close()
    return jsonify({"history": result})


@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({
        "service": "medical-chatbot-agent",
        "status": "running",
        "ollama_available": check_ollama_status(),
        "model": MODEL_NAME
    })


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)