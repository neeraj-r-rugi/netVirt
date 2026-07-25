import argparse
import sys
import yaml
import time
import random
import threading
import subprocess
import tui

parsed_args = None
stop_event = threading.Event()
print_lock = threading.Lock()


def build_netem_cmd(dev, scenario):
    """Build a `tc qdisc add ... netem ...` command list from a scenario dict."""
    cmd = ["sudo", "tc", "qdisc", "add", "dev", dev, "root", "netem"]

    if "delay" in scenario:
        d = scenario["delay"]
        cmd += ["delay", d["time"]]
        if "jitter" in d:
            cmd.append(d["jitter"])
            if "correlation" in d:
                cmd.append(d["correlation"])
        if "distribution" in d:
            cmd += ["distribution", d["distribution"]]

    if "loss" in scenario:
        l = scenario["loss"]
        if "percent" in l:
            cmd += ["loss", l["percent"]]
            if "correlation" in l:
                cmd.append(l["correlation"])
        elif "model" in l:
            cmd += ["loss", l["model"]] + [str(p) for p in l.get("params", [])]

    if "duplicate" in scenario:
        du = scenario["duplicate"]
        cmd += ["duplicate", du["percent"]]
        if "correlation" in du:
            cmd.append(du["correlation"])

    if "corrupt" in scenario:
        c = scenario["corrupt"]
        cmd += ["corrupt", c["percent"]]
        if "correlation" in c:
            cmd.append(c["correlation"])

    if "reorder" in scenario:
        r = scenario["reorder"]
        cmd += ["reorder", r["percent"]]
        if "correlation" in r:
            cmd.append(r["correlation"])
        if "gap" in r:
            cmd += ["gap", str(r["gap"])]

    if "rate" in scenario:
        ra = scenario["rate"]
        cmd += ["rate", ra["value"]]
        if "packet_overhead" in ra:
            cmd.append(str(ra["packet_overhead"]))
        if "cell_size" in ra:
            cmd.append(str(ra["cell_size"]))
        if "cell_overhead" in ra:
            cmd.append(str(ra["cell_overhead"]))

    if "limit" in scenario:
        cmd += ["limit", str(scenario["limit"])]

    if "slot" in scenario:
        s = scenario["slot"]
        cmd += ["slot", s["min_delay"], s["max_delay"]]
        if "packets" in s:
            cmd += ["packets", str(s["packets"])]
        if "bytes" in s:
            cmd += ["bytes", str(s["bytes"])]

    return cmd


def clear_qdisc(dev):
    subprocess.run(["sudo", "tc", "qdisc", "del", "dev", dev, "root"],
                    capture_output=True)


def apply_scenario(dev, scenario):
    """Apply a scenario's netem params to a single interface."""
    clear_qdisc(dev)
    cmd = build_netem_cmd(dev, scenario)
    result = subprocess.run(cmd, capture_output=True, text=True)
    with print_lock:
        if result.returncode != 0:
            print(f"    [{dev}] [ERROR] {result.stderr.strip()}")
        else:
            print(f"    [{dev}] [OK] Applied")


def run_direction(label, dev, scenario_list, randomize):
    """Independently cycle a device (wlan0/ifb0) through its own scenario list."""
    global parsed_args

    while not stop_event.is_set():
        ordered = scenario_list[:]
        if randomize:
            random.shuffle(ordered)

        for scenario in ordered:
            if stop_event.is_set():
                break

            with print_lock:
                print(f"[{label}] Running scenario: {scenario['name']}")
                print(f"    Description: {scenario['description']}")
                print(f"    Duration: {scenario['duration']} seconds")
                print(f"    Delay: {scenario.get('delay', 'N/A')}")
                print(f"    Rate: {scenario.get('rate', 'N/A')}")

            apply_scenario(dev, scenario)

            with print_lock:
                print(f"[{label}] ================================")

            wait_time = parsed_args.switch_time if parsed_args.switch_time else scenario["duration"]
            # Sleep in small increments so we notice stop_event promptly
            slept = 0
            while slept < wait_time and not stop_event.is_set():
                step = min(1, wait_time - slept)
                time.sleep(step)
                slept += step

        # if not randomize:
        #     # Named scenario(s) run once through in order, then this direction stops
        #     break

    clear_qdisc(dev)


def resolve_direction_scenarios(all_scenarios, direction_names, shared_names):
    """
    Priority for a direction (upload/download):
      1. explicit direction-specific names
      2. shared --scenario-name
      3. all scenarios (random loop)
    Returns (scenario_list, randomize)
    """
    
    names = direction_names if direction_names else shared_names

    if names:
        selected = [s for s in all_scenarios if s["name"] in names]
        if not selected:
            print(f"No matching scenarios found for names: {names}")
            sys.exit(1)
        return selected, False

    return all_scenarios, True


def print_initial_info(upload_scenarios, download_scenarios, upload_random, download_random):
    global parsed_args
    print("Dynamic Network Virtualisation")
    print("================================")
    print(f"Using YAML file: {parsed_args.file}")
    print(f"Default Switch time: {parsed_args.switch_time} seconds")
    print(f"Client Upload:   {parsed_args.ifb_interface}")
    print(f"Client Download:  {parsed_args.wlan_interface}")
    print("--------------Selected------------------")
    if upload_random:
        print("Upload:   running all scenarios in a random loop")
    else:
        print(f"Upload:   {[s['name'] for s in upload_scenarios]}")
    if download_random:
        print("Download: running all scenarios in a random loop")
    else:
        print(f"Download: {[s['name'] for s in download_scenarios]}")
    print("================================")


def load_yaml_file(file_path):
    with open(file_path, "r") as file:
        return yaml.safe_load(file)


def main():
    global parsed_args
    parser = argparse.ArgumentParser(description="Dynamic Network Virtualisation.")
    parser.add_argument("--file", "-f", required=True, help="Location to the yaml file with scenarios")
    parser.add_argument("--switch-time", "-t", type=int, default=None,
                         help="Time to switch between individual scenarios in seconds (applies to both directions)")
    parser.add_argument("--scenario-name", "-s", default=None, nargs="+",
                         help="Shared scenario name(s) to run on BOTH upload and download. "
                              "If not provided (and no direction-specific flag is given), "
                              "all scenarios are run in a random loop.")
    parser.add_argument("--upload-scenario", "-su", default=None, nargs="+",
                         help="Scenario name(s) to run on upload (wlan0) only. "
                              "Overrides --scenario-name for the upload direction.")
    parser.add_argument("--download-scenario", "-sd", default=None, nargs="+",
                         help="Scenario name(s) to run on download (ifb0) only. "
                              "Overrides --scenario-name for the download direction.")
    parser.add_argument("--wlan-interface", "-w", default="wlan0", help="WLAN interface to use for upload shaping")
    parser.add_argument("--ifb-interface", "-i", default="ifb0", help="IFB interface to use for download shaping")
    parser.add_argument("--tui", action="store_true", help="Enable TUI (text user interface) mode", default=False)
    parsed_args = parser.parse_args()

    if parsed_args.switch_time is not None and parsed_args.switch_time <= 0:
        print("Switch time must be greater than 0")
        sys.exit(1)

    scenarios = load_yaml_file(parsed_args.file)
    if not scenarios or "Scenarios" not in scenarios:
        print("No scenarios found in the YAML file.")
        sys.exit(1)

    all_scenarios = scenarios["Scenarios"]
    
    if not parsed_args.tui:
        upload_scenarios, upload_random = resolve_direction_scenarios(
            all_scenarios, parsed_args.upload_scenario, parsed_args.scenario_name)
        download_scenarios, download_random = resolve_direction_scenarios(
            all_scenarios, parsed_args.download_scenario, parsed_args.scenario_name)
    else:
        upload_scenarios, download_scenarios = tui.select_scenarios(all_scenarios)
        if not upload_scenarios and not download_scenarios:
            print("No scenarios selected. Exiting.")
            sys.exit(0) 
        upload_random = False
        download_random = False
        
    

    print_initial_info(upload_scenarios, download_scenarios, upload_random, download_random)

    """
    wlan0(outgress) -> outgoing traffic. Behaves as Clients Download Link from virtual network env
    ifb0(ingress) -> incoming traffic. Behaves as Clients Upload Link to virtual network env
    """
    
    threads = [
        threading.Thread(target=run_direction, args=("UPLOAD", parsed_args.ifb_interface, upload_scenarios, upload_random), daemon=True),
        threading.Thread(target=run_direction, args=("DOWNLOAD", parsed_args.wlan_interface, download_scenarios, download_random), daemon=True),
    ]

    for t in threads:
        t.start()

    try:
        # Keep main thread alive while workers run; join with timeout so Ctrl+C is responsive
        while any(t.is_alive() for t in threads):
            for t in threads:
                t.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\nInterrupted — stopping and cleaning up qdiscs...")
        stop_event.set()
        for t in threads:
            t.join(timeout=5)
        clear_qdisc(parsed_args.wlan_interface)
        clear_qdisc(parsed_args.ifb_interface)
        sys.exit(0)


if __name__ == "__main__":
    main()