import requests

# Test which servers are UP (LIVE; Baker and Charlie commented out)
urls_to_test = [
    ("LIVE", "https://war-service-live.foxholeservices.com/api/worldconquest/war"),
    # ("BAKER", "https://war-service-live-2.foxholeservices.com/api/worldconquest/war"),
    # ("CHARLIE", "https://war-service-live-3.foxholeservices.com/api/worldconquest/war"),
]

HEADERS = {
    "User-Agent": "FoxholeWarBot/3.0 From .colibri"
}

print("Starting Diagnostic.")

for name, url in urls_to_test:
    print(f"Testing {name}...")
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
        print(f"   Status: {response.status_code}")
        if response.status_code == 200:
            data = response.json()
            print("   Success, this shard is responding.")
            print(
                f"   War #{data.get('warNumber')} | Winner: {data.get('winner')} "
                f"| Required VPs: {data.get('requiredVictoryTowns')}"
            )
        else:
            print("   Failed to get an answer.")
    except requests.RequestException as e:
        print(f"   Failed to connect : {e}")
    print("-" * 30)
