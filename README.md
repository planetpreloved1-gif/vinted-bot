# Vinted Discord Bot - Railway Deployment Guide

## 📦 What's Included

- `vinted_bot_debug.py` - Your bot with all features (profitability, filtering, etc.)
- `requirements.txt` - Python dependencies
- `.env.example` - Template for local testing
- This README

## 🚀 Quick Deploy to Railway (5 minutes)

### Method 1: GitHub (Recommended)

1. **Create a GitHub account** (if you don't have one): https://github.com/join

2. **Create a new repository:**
   - Go to https://github.com/new
   - Name it: `vinted-bot`
   - Make it Private
   - Click "Create repository"

3. **Upload files:**
   - Click "uploading an existing file"
   - Drag and drop these files:
     - `vinted_bot_debug.py`
     - `requirements.txt`
     - `README.md` (this file)
   - **DON'T upload `.env`** - we'll set secrets in Railway
   - Click "Commit changes"

4. **Deploy to Railway:**
   - Go to https://railway.app/
   - Sign in with GitHub
   - Click "New Project"
   - Click "Deploy from GitHub repo"
   - Select `vinted-bot`
   - Railway auto-detects Python and starts deploying!

5. **Set Environment Variables:**
   - In Railway, click your project
   - Click "Variables" tab
   - Click "New Variable"
   - Add these two:
     - `DISCORD_TOKEN` = `your_actual_discord_token`
     - `CHANNEL_ID` = `1466099001743900674`
   - Bot will auto-restart with new variables!

6. **Done!** Check Discord - bot should send "🚀 Vinted Bot is now online!"

---

### Method 2: Railway CLI (Alternative)

If you prefer command line:

```bash
# Install Railway CLI
npm i -g @railway/cli

# Login
railway login

# Initialize project
railway init

# Link to new project
railway link

# Set environment variables
railway variables set DISCORD_TOKEN="your_token"
railway variables set CHANNEL_ID="1466099001743900674"

# Deploy
railway up
```

---

## 🔧 Configuration

### Change Keywords

Edit `vinted_bot_debug.py` line 22:

```python
KEYWORDS = [ 
    "clothes bundle",      # Change these
    "clothing bundle",     # to whatever
    "wardrobe bundle",     # you want!
]
```

Redeploy after changing.

### Change Max Price

Edit line 32:
```python
MAX_PRICE = 20  # Change to your preferred max price
```

### Change Scan Interval

Edit line 33:
```python
SCAN_INTERVAL = 1800  # Change to seconds (1800 = 30 minutes)
```

---

## 📊 Features Included

✅ **Smart Filtering:**
- Filters out kids items, toys, electronics, jewelry
- Only shows clothing bundles
- Word-boundary matching (won't block "wearing" when banning "ring")

✅ **Profitability Scoring:**
- Calculates items per bundle
- Shows price per item
- Highlights great deals (70+ score = 🔥)
- Detects brand names (Nike, Adidas, etc.)

✅ **Anti-Detection:**
- Rotating user agents
- Random delays between requests
- Session cookie management
- Automatic backoff on 403 errors

✅ **Persistent Storage:**
- Remembers seen items in `seen_items.txt`
- Won't post duplicates

---

## 🐛 Troubleshooting

### Bot connects but no items posted

**Check the logs in Railway:**
1. Go to your Railway project
2. Click "Deployments" tab
3. Click latest deployment
4. Check logs for errors

**Common issues:**
- `Status: 403` → Vinted blocking requests (should auto-backoff for 20 mins)
- `Found 0 raw items` → Price or CSS selectors changed (let me know!)
- `DISCORD_TOKEN not found` → Check environment variables are set

### Bot stops after a while

Railway free tier has some limits. Check:
- Go to Railway dashboard
- Click "Usage" - make sure you're not over limits
- Free tier: $5 credit/month (usually plenty for a Discord bot)

### Want to see logs live

```bash
railway logs --follow
```

---

## 💰 Cost

**Railway:** $5 free credit/month (renews monthly)
- This bot uses ~$2-4/month
- If you exceed, it's pay-as-you-go ($0.000231/minute)

---

## 🔐 Security Notes

- Never commit `.env` file to GitHub
- Use Railway environment variables for secrets
- Keep your repository private
- Your Discord token in Railway is encrypted

---

## 📝 Local Testing (Optional)

If you want to test locally before deploying:

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```

2. Edit `.env` with your values:
   ```
   DISCORD_TOKEN=your_token_here
   CHANNEL_ID=1466099001743900674
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Run:
   ```bash
   python vinted_bot_debug.py
   ```

---

## 🆘 Need Help?

Common commands in Railway dashboard:
- **Restart bot:** Click "Deploy" → "Restart"
- **View logs:** Click "Deployments" → Latest → Logs
- **Change variables:** Click "Variables" → Edit

---

## ✨ You're All Set!

Your bot should now be:
- ✅ Running 24/7 on Railway
- ✅ Scanning Vinted every 30 minutes
- ✅ Posting clothing bundles to Discord
- ✅ Scoring deals for profitability
- ✅ Avoiding detection with smart delays

Enjoy finding those profitable bundles! 🎉
