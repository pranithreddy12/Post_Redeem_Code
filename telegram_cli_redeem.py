"""
Multi-Account API-Based Telegram Gift Code Redemption Script (CLI Version)
===========================================================================
This script monitors Telegram for gift codes and automatically redeems them
across multiple accounts for 3 different websites using API requests.

Features:
- CLI-based token entry (no token files needed)
- Two modes: Manual code entry or Telegram listener
- Concurrent redemption across all accounts and websites (simultaneously)
- Auto-retry logic (3 attempts per failed request)
- Real-time status reporting
- Robust error handling
"""

import asyncio
import aiohttp
import hashlib
import json
import time
import uuid
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from telethon import TelegramClient, events

# =====================================================
# CONFIGURATION
# =====================================================

# Telegram Credentials (Userbot)
API_ID = 37775248
API_HASH = "88c9cb8706d5a3223942a1c87d0088d3"

# Website Configurations
WEBSITES = {
    "91club": {
        "url": "https://91clubapi.com/api/webapi/ConversionRedpage",
        "origin": "https://www.91appq.com"
    },
    "in999": {
        "url": "https://api.in999api.com/api/webapi/ConversionRedpage",
        "origin": "https://www.in999.com"
    },
    "55club": {
        "url": "https://api.55clubapi.com/api/webapi/ConversionRedpage",
        "origin": "https://www.55club.com"
    }
}

# Regex for gift code detection (HEX, 16-32 chars, must have letters and numbers)
CODE_REGEX = re.compile(
    r'\b(?=[A-Z0-9]{16,32}\b)(?=.*[A-Z])(?=.*\d)[A-Z0-9]+\b'
)

# Debounce settings
LAST_CODE_TIME = {}
CODE_COOLDOWN = 20  # seconds

# Message age limit - skip messages older than this (in seconds)
# This prevents processing stale/delayed messages that arrive late
MESSAGE_AGE_LIMIT = 30  # seconds - messages older than 30 seconds will be skipped

# Retry settings
MAX_RETRIES = 3
RETRY_DELAY = 1  # seconds

# =====================================================
# CLI TOKEN MANAGEMENT
# =====================================================
# ===
def input_tokens_cli(website_name):
    """
    Get tokens via CLI for a specific website
    Returns: list of tokens
    """
    print(f"\n{'='*80}")
    print(f"🔑 TOKEN ENTRY FOR {website_name.upper()}")
    print(f"{'='*80}")
    print(f"\nInstructions:")
    print(f"- Enter your authentication tokens (Bearer tokens)")
    print(f"- Enter one token per line")
    print(f"- When done, type 'DONE' on a new line")
    print(f"- To cancel, type 'CANCEL'")
    print(f"{'='*80}\n")
    
    tokens = []
    token_num = 1
    
    while True:
        try:
            if token_num>15:
                print("Max Limit Exceeded.")
                break
            token = input(f"Token {token_num} (or DONE/CANCEL): ").strip()
            
            if token.upper() == 'DONE':
                if len(tokens) == 0:
                    print("❌ No tokens entered. Please enter at least one token.")
                    continue
                break
            elif token.upper() == 'CANCEL':
                print("\n❌ Token entry cancelled.")
                return None
            elif not token:
                print("❌ Empty input. Please enter a valid token or type DONE.")
                continue
            
            # Validate token format
            if not token.startswith("Bearer "):
                print("⚠️  Warning: Token should start with 'Bearer '. Adding it automatically...")
                token = f"Bearer {token}"
            
            if len(token) < 50:
                print("⚠️  Warning: Token seems too short. JWT tokens are typically longer.")
                confirm = input("   Add this token anyway? (y/n): ").strip().lower()
                if confirm != 'y':
                    print("❌ Token skipped.\n")
                    continue
            
            tokens.append(token)
            print(f"✅ Token {token_num} added successfully!\n")
            token_num += 1
            
        except KeyboardInterrupt:
            print("\n\n❌ Token entry interrupted.")
            return None
    
    print(f"\n✅ Total tokens entered for {website_name}: {len(tokens)}")
    return tokens


def input_tokens_for_website_cli(website_name):
    """
    Get tokens for a specific website via CLI
    
    Args:
        website_name: Name of the website to get tokens for
    
    Returns: dict mapping website name to list of tokens
    """
    print(f"\n{'#'*80}")
    print(f"# CLI TOKEN ENTRY MODE")
    print(f"# Enter your authentication tokens for {website_name.upper()}")
    print(f"{'#'*80}\n")
    
    tokens = input_tokens_cli(website_name)
    
    if tokens is None:
        # User cancelled
        print(f"\n❌ Setup cancelled. Exiting...")
        sys.exit(0)
    
    # Return dict with only the selected website
    all_tokens = {website_name: tokens}
    
    return all_tokens


def validate_token(token):
    """
    Validate token format
    Returns: True if valid, False otherwise
    """
    # Basic validation - should start with "Bearer " and have reasonable length
    if not token.startswith("Bearer "):
        return False
    if len(token) < 50:  # JWT tokens are typically long
        return False
    return True


def input_channel_id_cli():
    """
    Get target channel ID via CLI
    Returns: int - channel ID
    """
    print(f"\n{'='*80}")
    print(f"📡 TELEGRAM CHANNEL ID ENTRY")
    print(f"{'='*80}")
    print(f"\nEnter the Telegram channel ID to monitor for gift codes.")
    print(f"Example: 1003527425912")
    print(f"{'='*80}\n")
    
    while True:
        try:
            channel_id_str = input("👉 Enter channel ID: ").strip()
            
            if not channel_id_str:
                print("❌ Empty input. Please enter a valid channel ID.")
                continue
            
            # Try to convert to integer
            try:
                channel_id = int(channel_id_str)
                print(f"✅ Channel ID set: {channel_id}")
                return channel_id
            except ValueError:
                print(f"❌ Invalid format. Channel ID must be a numeric value.")
        
        except KeyboardInterrupt:
            print("\n\n❌ Channel ID entry cancelled. Exiting...")
            sys.exit(0)


# =====================================================
# SIGNATURE GENERATION
# =====================================================

def generate_signature(gift_code, language, random_val):
    """
    Generate API signature using MD5 hash
    IMPORTANT: Timestamp is NOT included in signature calculation!
    
    Args:
        gift_code: The gift code to redeem
        language: Language code (0 for default)
        random_val: Random UUID string without dashes
    
    Returns: Uppercase MD5 hash string
    """
    # Build data for signature (WITHOUT timestamp)
    data_for_signature = {
        "giftCode": gift_code,
        "language": language,
        "random": random_val
    }
    
    # Generate JSON string (no spaces, compact format)
    json_str = json.dumps(data_for_signature, separators=(",", ":"), ensure_ascii=False)
    
    # Calculate MD5 hash
    signature = hashlib.md5(json_str.encode()).hexdigest().upper()
    
    return signature


# =====================================================
# API REDEMPTION
# =====================================================

async def redeem_code_for_website(session, website_name, config, token, gift_code, account_num, retry_count=0):
    """
    Redeem gift code for a specific website
    
    Args:
        session: aiohttp ClientSession
        website_name: Name of the website (91club, in999, 55club)
        config: Website configuration dict
        token: Authentication token
        gift_code: Gift code to redeem
        account_num: Account number (for logging)
        retry_count: Current retry attempt
    
    Returns: dict with status and info
    """
    try:
        # Generate random values
        language = 0
        random_val = str(uuid.uuid4()).replace("-", "")
        timestamp = int(time.time())
        
        # Generate signature
        signature = generate_signature(gift_code, language, random_val)
        
        # Build final payload
        payload = {
            "giftCode": gift_code,
            "language": language,
            "random": random_val,
            "timestamp": timestamp,
            "signature": signature
        }
        
        # Convert to JSON string
        final_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        
        # Prepare headers
        headers = {
            "Authorization": token,
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": config["origin"],
            "Referer": f"{config['origin']}/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
            "ar-origin": config["origin"],
            "Content-Length": str(len(final_body))
        }
        
        # Make API request
        async with session.post(
            config["url"],
            data=final_body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=10)
        ) as response:
            response_text = await response.text()
            response_data = json.loads(response_text)
            
            # Check response
            code = response_data.get("code")
            msg = response_data.get("msg", "")
            
            if code == 0 or code == "0":
                # Success
                print(f"✅ [{website_name}] Account {account_num}: SUCCESS - {msg}")
                return {"success": True, "website": website_name, "account": account_num, "message": msg}
            else:
                # Failure
                error_msg = f"Code {code}: {msg}"
                print(f"❌ [{website_name}] Account {account_num}: FAILED - {error_msg}")
                
                # Retry logic for certain errors
                if retry_count < MAX_RETRIES and code in [1, "1", 5, "5"]:  # Rate limit or wrong signature
                    retry_wait = 2 if code in [1, "1"] else RETRY_DELAY  # Longer wait for rate limit
                    print(f"🔄 [{website_name}] Account {account_num}: Retrying in {retry_wait}s ({retry_count + 1}/{MAX_RETRIES})...")
                    await asyncio.sleep(retry_wait)
                    return await redeem_code_for_website(
                        session, website_name, config, token, gift_code, account_num, retry_count + 1
                    )
                
                return {"success": False, "website": website_name, "account": account_num, "message": error_msg}
    
    except asyncio.TimeoutError:
        error_msg = "Request timeout"
        print(f"⏱️ [{website_name}] Account {account_num}: {error_msg}")
        
        # Retry on timeout
        if retry_count < MAX_RETRIES:
            print(f"🔄 [{website_name}] Account {account_num}: Retrying ({retry_count + 1}/{MAX_RETRIES})...")
            await asyncio.sleep(RETRY_DELAY)
            return await redeem_code_for_website(
                session, website_name, config, token, gift_code, account_num, retry_count + 1
            )
        
        return {"success": False, "website": website_name, "account": account_num, "message": error_msg}
    
    except Exception as e:
        error_msg = f"Error: {str(e)}"
        print(f"💥 [{website_name}] Account {account_num}: {error_msg}")
        return {"success": False, "website": website_name, "account": account_num, "message": error_msg}


async def redeem_all_accounts(all_tokens, gift_code, selected_website=None):
    """
    Redeem gift code across all accounts and websites concurrently
    
    Args:
        all_tokens: Dict mapping website name to list of tokens
        gift_code: Gift code to redeem
        selected_website: Optional website name to filter by (None = all websites)
    
    Returns: dict with statistics
    """
    print(f"\n{'='*80}")
    print(f"🚀 STARTING CONCURRENT REDEMPTION FOR CODE: {gift_code}")
    if selected_website:
        print(f"🌐 Website: {selected_website}")
    else:
        print(f"🌐 All Websites")
    print(f"{'='*80}\n")
    
    start_time = time.time()
    
    # Sequential delay between each request to guarantee no rate limiting
    REQUEST_GAP = 0.5  # 500ms between each request
    RATE_LIMIT_MAX_RETRIES = 5  # More retries specifically for rate limit errors
    
    # Build list of all (website, token, account_num) combinations
    request_queue = []
    
    for website_name, config in WEBSITES.items():
        # Skip if website filter is active and doesn't match
        if selected_website and website_name != selected_website:
            continue
            
        tokens = all_tokens.get(website_name, [])
        for account_num, token in enumerate(tokens, start=1):
            request_queue.append((website_name, config, token, account_num))
    
    total_accounts = len(request_queue)
    print(f"⚡ Sending {total_accounts} sequential requests ({REQUEST_GAP*1000:.0f}ms apart)...\n")
    
    results = []
    
    async with aiohttp.ClientSession() as session:
        for i, (website_name, config, token, account_num) in enumerate(request_queue):
            # Send request
            result = await redeem_code_for_website(
                session, website_name, config, token, gift_code, account_num
            )
            
            # If rate limited, retry with exponential backoff
            retry = 0
            while (isinstance(result, dict) and not result.get("success") 
                   and "Code 1:" in result.get("message", "") 
                   and retry < RATE_LIMIT_MAX_RETRIES):
                retry += 1
                wait_time = 2 ** retry  # Exponential backoff: 2s, 4s, 8s, 16s, 32s
                print(f"🔄 [{website_name}] Account {account_num}: Rate limited - retrying in {wait_time}s ({retry}/{RATE_LIMIT_MAX_RETRIES})...")
                await asyncio.sleep(wait_time)
                result = await redeem_code_for_website(
                    session, website_name, config, token, gift_code, account_num
                )
            
            results.append(result)
            
            # Wait before next request (skip delay after last request)
            if i < len(request_queue) - 1:
                await asyncio.sleep(REQUEST_GAP)
    
    # Calculate statistics
    total_requests = len(results)
    successful = sum(1 for r in results if isinstance(r, dict) and r.get("success"))
    failed = total_requests - successful
    
    # Statistics by website
    stats_by_website = {}
    websites_to_check = [selected_website] if selected_website else WEBSITES.keys()
    for website_name in websites_to_check:
        website_results = [r for r in results if isinstance(r, dict) and r.get("website") == website_name]
        website_success = sum(1 for r in website_results if r.get("success"))
        stats_by_website[website_name] = {
            "success": website_success,
            "failed": len(website_results) - website_success,
            "total": len(website_results)
        }
    
    elapsed_time = time.time() - start_time
    
    # Print summary
    print(f"\n{'='*80}")
    print(f"📊 REDEMPTION SUMMARY FOR CODE: {gift_code}")
    print(f"{'='*80}")
    print(f"⏱️  Total Time: {elapsed_time:.2f} seconds")
    print(f"📈 Overall: {successful} succeeded, {failed} failed (out of {total_requests} total)")
    print(f"\n🌐 By Website:")
    for website_name, stats in stats_by_website.items():
        print(f"   [{website_name}]: ✅ {stats['success']} / ❌ {stats['failed']} (Total: {stats['total']})")
    print(f"{'='*80}\n")
    
    return {
        "total": total_requests,
        "successful": successful,
        "failed": failed,
        "by_website": stats_by_website,
        "elapsed_time": elapsed_time
    }


# =====================================================
# TELEGRAM MONITORING
# =====================================================

async def start_telegram_monitor(all_tokens, channel_id, selected_website=None):
    """
    Start Telegram client and monitor for gift codes
    
    Args:
        all_tokens: Dict mapping website name to list of tokens
        channel_id: Target channel ID to monitor
        selected_website: Optional website name to filter by (None = all websites)
    """
    print(f"\n{'🔗'*40}")
    print(f"🔗 CONNECTING TO TELEGRAM...")
    print(f"{'🔗'*40}\n")
    
    # Initialize Telegram client
    client = TelegramClient('telegram_session', API_ID, API_HASH)
    
    await client.start()
    
    print(f"✅ Connected to Telegram successfully!")
    print(f"📡 Monitoring channel ID: {channel_id}")
    if selected_website:
        print(f"🌐 Website Filter: {selected_website} only")
    else:
        print(f"🌐 Website Filter: All websites")
    print(f"👂 Listening for gift codes...\n")
    
    # Message handler - catch_up=False ensures we only process real-time messages
    @client.on(events.NewMessage(chats=channel_id))
    async def handler(event):
        message = event.message.message
        
        # Get current time and message time
        current_time = datetime.now(timezone.utc)
        message_time = event.message.date
        
        # Ensure message_time is timezone-aware
        if message_time.tzinfo is None:
            message_time = message_time.replace(tzinfo=timezone.utc)
        
        # Calculate message age in seconds
        message_age = (current_time - message_time).total_seconds()
        
        # Debug: Print received message with age
        timestamp = time.strftime("%H:%M:%S")
        print(f"📩 [{timestamp}] NEW MESSAGE (age: {message_age:.1f}s): {message[:100] if message else '(empty)'}{'...' if message and len(message) > 100 else ''}")
        
        # Skip old messages that arrived late
        if message_age > MESSAGE_AGE_LIMIT:
            print(f"⏭️  SKIPPING - Message is {message_age:.1f}s old (limit: {MESSAGE_AGE_LIMIT}s) - likely delayed/stale")
            return
        
        if not message:
            return
        
        # Extract gift code
        matches = re.findall(CODE_REGEX, message.upper())
        
        if not matches:
            return
        
        gift_code = matches[0]  # Take first valid code
        
        # Debounce check
        current_time = time.time()
        if gift_code in LAST_CODE_TIME:
            if current_time - LAST_CODE_TIME[gift_code] < CODE_COOLDOWN:
                print(f"⏭️  Skipping duplicate code {gift_code} (cooldown active)\n")
                return
        
        LAST_CODE_TIME[gift_code] = current_time
        
        print(f"\n{'🎁'*40}")
        print(f"🎁 GIFT CODE DETECTED: {gift_code}")
        print(f"{'🎁'*40}\n")
        
        # Redeem across all accounts (with optional website filter)
        await redeem_all_accounts(all_tokens, gift_code, selected_website)
        
        print(f"✨ Ready for next code...\n")
    
    # Keep the client running
    print(f"{'✨'*40}")
    print(f"✨ SYSTEM READY - Waiting for gift codes...")
    print(f"{'✨'*40}\n")
    
    await client.run_until_disconnected()


# =====================================================
# MENU FUNCTIONS
# =====================================================

def show_main_menu():
    """
    Display main menu with two options
    Returns: 1 for manual code entry, 2 for next menu
    """
    print(f"\n{'='*80}")
    print(f"🎯 MAIN MENU - SELECT OPERATION MODE")
    print(f"{'='*80}")
    print(f"\nPlease select an option:")
    print(f"\n1. ⌨️  Manual Code Entry (Enter codes again and again)")
    print(f"2. 🚀 Get Started (Proceed to next menu for Telegram listener)")
    print(f"\n0. 🚪 Exit")
    print(f"\n{'='*80}")
    
    while True:
        try:
            choice = input("\n👉 Enter your choice (0-2): ").strip()
            
            if choice == "0":
                print("\n👋 Exiting...")
                sys.exit(0)
            elif choice == "1":
                return 1  # Manual code entry
            elif choice == "2":
                return 2  # Next menu
            else:
                print("❌ Invalid choice. Please enter 0, 1, or 2.")
        except KeyboardInterrupt:
            print("\n\n👋 Exiting...")
            sys.exit(0)


def show_website_menu():
    """
    Display website selection menu
    Returns: selected website name or None for all websites
    """
    print(f"\n{'='*80}")
    print(f"🌐 WEBSITE SELECTION MENU")
    print(f"{'='*80}")
    print(f"\nPlease select a website domain:")
    print(f"\n1. 91club (91appq.com)")
    print(f"2. in999 (in999.com)")
    print(f"3. 55club (55club.com)")
    print(f"\n0. Exit")
    print(f"\n{'='*80}")
    
    while True:
        try:
            choice = input("\n👉 Enter your choice (0-3): ").strip()
            
            if choice == "0":
                print("\n👋 Exiting...")
                sys.exit(0)
            elif choice == "1":
                return "91club"
            elif choice == "2":
                return "in999"
            elif choice == "3":
                return "55club"
            else:
                print("❌ Invalid choice. Please enter a number between 0-3.")
        except KeyboardInterrupt:
            print("\n\n👋 Exiting...")
            sys.exit(0)


async def manual_code_entry_mode(all_tokens, selected_website=None):
    """
    Manual code entry mode - allows user to enter codes manually
    
    Args:
        all_tokens: Dict mapping website name to list of tokens
        selected_website: Optional website name to filter by (None = all websites)
    """
    print(f"\n{'='*80}")
    print(f"⌨️  MANUAL CODE ENTRY MODE")
    print(f"{'='*80}")
    if selected_website:
        print(f"🌐 Website: {selected_website}")
    else:
        print(f"🌐 Website: All websites")
    print(f"\nEnter gift codes to redeem them.")
    print(f"Type 'exit' or 'quit' to return to main menu.")
    print(f"{'='*80}\n")
    
    while True:
        try:
            code_input = input("👉 Enter gift code: ").strip().upper()
            
            if code_input.lower() in ['exit', 'quit', 'q']:
                print("\n🔙 Returning to main menu...")
                break
            
            if not code_input:
                print("❌ Empty input. Please enter a valid code.\n")
                continue
            
            # Validate code format
            if not re.match(CODE_REGEX, code_input):
                print(f"⚠️  Warning: Code '{code_input}' doesn't match expected format (16-32 hex chars with letters and numbers)")
                confirm = input("   Continue anyway? (y/n): ").strip().lower()
                if confirm != 'y':
                    print("❌ Code rejected.\n")
                    continue
            
            # Redeem the code
            await redeem_all_accounts(all_tokens, code_input, selected_website)
            
            print(f"\n✨ Ready for next code...\n")
        
        except KeyboardInterrupt:
            print("\n\n🔙 Returning to main menu...")
            break
        except Exception as e:
            print(f"💥 Error: {e}\n")


# =====================================================
# MAIN
# =====================================================

async def main():
    """
    Main entry point
    """
    print(f"\n{'#'*80}")
    print(f"# Multi-Account API-Based Gift Code Redemption Bot (CLI Version)")
    print(f"# CLI-based token entry with flexible operation modes")
    print(f"{'#'*80}\n")
    
    # STEP 1: Select website first
    selected_website = show_website_menu()
    
    if selected_website:
        print(f"\n✅ Selected Website: {selected_website}")
    else:
        print(f"\n❌ No website selected. Exiting.")
        sys.exit(1)
    
    # STEP 2: Get tokens via CLI (only for selected website)
    print(f"\n📝 Starting CLI token entry process for {selected_website}...\n")
    all_tokens = input_tokens_for_website_cli(selected_website)
    
    print(f"\n🔍 Validating tokens...")
    validated_tokens = {}
    total_valid = 0
    total_invalid = 0
    
    # Validate tokens for the selected website
    tokens = all_tokens.get(selected_website, [])
    valid_tokens = []
    print(f"\n[{selected_website}]:")
    for i, token in enumerate(tokens, start=1):
        if validate_token(token):
            valid_tokens.append(token)
            print(f"   ✅ Token {i}: Valid")
            total_valid += 1
        else:
            print(f"   ⚠️  Token {i}: Invalid format (skipping)")
            total_invalid += 1
    
    validated_tokens[selected_website] = valid_tokens
    
    if total_valid == 0:
        print(f"\n❌ No valid tokens found for {selected_website}. Exiting.")
        sys.exit(1)
    
    if total_invalid > 0:
        print(f"\n⚠️  {total_invalid} invalid tokens were skipped")
    
    print(f"\n✅ {total_valid} total valid tokens ready for {selected_website}")
    print(f"📊 {len(valid_tokens)} accounts will be used\n")
    
    # Main loop
    while True:
        # Show main menu
        main_choice = show_main_menu()
        
        if main_choice == 1:
            # Manual code entry mode
            print(f"\n✅ Selected: Manual Code Entry Mode")
            print(f"🌐 Website: {selected_website}")
            print(f"📊 {len(validated_tokens[selected_website])} accounts will be used\n")
            
            # Start manual code entry mode
            await manual_code_entry_mode(validated_tokens, selected_website)
        
        elif main_choice == 2:
            # Next menu - Telegram listener mode
            print(f"\n✅ Selected: Get Started (Telegram Listener Mode)")
            print(f"🌐 Website: {selected_website}")
            print(f"📊 {len(validated_tokens[selected_website])} accounts will be used\n")
            
            # Get channel ID via CLI
            channel_id = input_channel_id_cli()
            
            # Start Telegram listener
            print(f"\n✅ Starting Telegram Listener...")
            await start_telegram_monitor(validated_tokens, channel_id, selected_website)
            
            # If we return from Telegram listener, exit
            break


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print(f"\n\n👋 Shutting down gracefully...")
        sys.exit(0)
    except Exception as e:
        print(f"\n\n💥 Fatal error: {e}")
        sys.exit(1)

