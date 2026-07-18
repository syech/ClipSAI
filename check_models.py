import os
from dotenv import load_dotenv
from google import genai

# Muat file .env secara otomatis
load_dotenv()

api_key = os.environ.get("GEMINI_API_KEY")
groq_key = os.environ.get("GROQ_API_KEY")

print("=========================================")
print("🤖 CLIPSAI - CLOUD CONNECTION CHECKER")
print("=========================================")

# 1. Cek Groq
if groq_key:
    print("✅ GROQ_API_KEY: Terdeteksi di sistem.")
else:
    print("❌ GROQ_API_KEY: Tidak ditemukan! Periksa file .env Anda.")

# 2. Cek Gemini & List Model
if not api_key:
    print("❌ GEMINI_API_KEY: Tidak ditemukan! Periksa file .env Anda.")
else:
    print("✅ GEMINI_API_KEY: Terdeteksi di sistem.")
    print("\n🔍 Menghubungi Server Google untuk Cek Model Aktif...")
    try:
        client = genai.Client(api_key=api_key)
        
        print("\n--- Daftar Semua Model Resmi dari Server Google ---")
        # Langsung print nama modelnya tanpa filter agar tidak error properti lagi
        for model in client.models.list():
            clean_name = model.name.replace("models/", "")
            print(f"👉 {clean_name}")
                
    except Exception as e:
        print(f"❌ Gagal mengambil data dari Google: {e}")