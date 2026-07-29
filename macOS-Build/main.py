import argparse
import sys
import yaml
import time
import random
import threading
import subprocess

parsed_args = None
stop_event = threading.Event()
print_lock = threading.Lock()

PF_ANCHOR_BACKUP = "/tmp/pinetem_pf_backup.conf"


def parse_percent(val):
    """Turn '5%' or '0.02%' into a 0-1 float for dnctl plr."""
    s = str(val).strip().rstrip("%")
    return float(s) / 100.0


def build_dnctl_cmd(pipe_num, scenario):
    """Build a `dnctl pipe N config ...` command from a scenario dict.
    Fields netem supports that dummynet does not (jitter, correlation,
    distribution, duplicate, corrupt, reorder, slot, loss.model, rate
    overhead knobs) are skipped, and reported back as warnings."""
    cmd = ["sudo", "dnctl", "pipe", str(pipe_num), "config"]
    warnings = []

    if "delay" in scenario:
        d = scenario["delay"]
        cmd += ["delay", d["time"]]
        for k in ("jitter", "correlation", "distribution"):
            if k in d:
                warnings.append(f"delay.{k}")

    if "loss" in scenario:
        l = scenario["loss"]
        if "percent" in l:
            cmd += ["plr", f"{parse_percent(l['percent']):.6f}"]
        elif "model" in l:
            warnings.append("loss.model")
        if "correlation" in l:
            warnings.append("loss.correlation")

    if "rate" in scenario:
        ra = scenario["rate"]
        cmd += ["bw", ra["value"]]
        for k in ("packet_overhead", "cell_size", "cell_overhead"):
            if k in ra:
                warnings.append(f"rate.{k}")

    if "limit" in scenario:
        cmd += ["queue", str(scenario["limit"])]

    for field in ("duplicate", "corrupt", "reorder", "slot"):
        if field in scenario:
            warnings.append(field)

    return cmd, warnings


def clear_pipe(pipe_num):
    subprocess.run(["sudo", "dnctl", "pipe", str(pipe_num), "delete"], capture_output=True)


def apply_scenario(pipe_num, scenario):
    clear_pipe(pipe_num)
    cmd, warnings = build_dnctl_cmd(pipe_num, scenario)
    result = subprocess.run(cmd, capture_output=True, text=True)
    with print_lock:
        if result.returncode != 0:
            print(f"    [pipe {pipe_num}] [ERROR] {result.stderr.strip()}")
        else:
            print(f"    [pipe {pipe_num}] [OK] Applied")
        if warnings:
            print(f"    [pipe {pipe_num}] [SKIPPED - unsupported by dummynet] {', '.join(warnings)}")


def run_direction(label, pipe_num, scenario_list, randomize):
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

            apply_scenario(pipe_num, scenario)

            with print_lock:
                print(f"[{label}] ================================")

            wait_time = parsed_args.switch_time if parsed_args.switch_time else scenario["duration"]
            slept = 0
            while slept < wait_time and not stop_event.is_set():
                step = min(1, wait_time - slept)
                time.sleep(step)
                slept += step

    clear_pipe(pipe_num)


def resolve_direction_scenarios(all_scenarios, direction_names, shared_names):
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
    print("Dynamic Network Virtualisation (macOS / dummynet)")
    print("================================")
    print(f"Using YAML file: {parsed_args.file}")
    print(f"Default Switch time: {parsed_args.switch_time} seconds")
    print(f"Shaping interface: {parsed_args.ifname}")
    print(f"Client Upload:   pipe {parsed_args.upload_pipe} (in)")
    print(f"Client Download: pipe {parsed_args.download_pipe} (out)")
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


def setup_pf(ifname, download_pipe, upload_pipe):
    """Back up the currently active pf ruleset, then load a minimal one that
    routes traffic on `ifname` through our two dummynet pipes. dnctl pipe
    configs are inert until some pf ruleset actually references them."""
    subprocess.run(f"sudo pfctl -s rules > {PF_ANCHOR_BACKUP} 2>/dev/null",
                    shell=True, capture_output=True)

    rules = (
        f"dummynet out quick on {ifname} all pipe {download_pipe}\n"
        f"dummynet in  quick on {ifname} all pipe {upload_pipe}\n"
    )
    proc = subprocess.run(["sudo", "pfctl", "-f", "-"], input=rules,
                           capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"[ERROR] Failed to load pf ruleset: {proc.stderr.strip()}")
        sys.exit(1)
    subprocess.run(["sudo", "pfctl", "-e"], capture_output=True)  # fine if already enabled
    print(f"[OK] pf ruleset loaded, shaping {ifname} in/out via pipes "
          f"{upload_pipe}/{download_pipe}")
    print("[NOTE] If Internet Sharing's NAT breaks after this, toggle Internet "
          "Sharing off/on in System Preferences to make it reassert its own pf rules.")


def teardown_pf():
    subprocess.run(["sudo", "pfctl", "-F", "rules"], capture_output=True)
    print("[OK] pf rules flushed. If Internet Sharing misbehaves, toggle it off/on.")


def main():
    global parsed_args
    parser = argparse.ArgumentParser(description="Dynamic Network Virtualisation (macOS).")
    parser.add_argument("--file", "-f", required=True, help="Location to the yaml file with scenarios")
    parser.add_argument("--switch-time", "-t", type=int, default=None,
                         help="Time to switch between individual scenarios in seconds (applies to both directions)")
    parser.add_argument("--scenario-name", "-s", default=None, nargs="+",
                         help="Shared scenario name(s) to run on BOTH upload and download.")
    parser.add_argument("--upload-scenario", "-su", default=None, nargs="+",
                         help="Scenario name(s) to run on upload only.")
    parser.add_argument("--download-scenario", "-sd", default=None, nargs="+",
                         help="Scenario name(s) to run on download only.")
    parser.add_argument("--ifname", default="en0",
                         help="Interface the AP/hotspot is broadcasting on (check with "
                              "`networksetup -listallhardwareports`)")
    parser.add_argument("--upload-pipe", type=int, default=2)
    parser.add_argument("--download-pipe", type=int, default=1)
    parsed_args = parser.parse_args()

    if parsed_args.switch_time is not None and parsed_args.switch_time <= 0:
        print("Switch time must be greater than 0")
        sys.exit(1)

    scenarios = load_yaml_file(parsed_args.file)
    if not scenarios or "Scenarios" not in scenarios:
        print("No scenarios found in the YAML file.")
        sys.exit(1)

    all_scenarios = scenarios["Scenarios"]

    upload_scenarios, upload_random = resolve_direction_scenarios(
        all_scenarios, parsed_args.upload_scenario, parsed_args.scenario_name)
    download_scenarios, download_random = resolve_direction_scenarios(
        all_scenarios, parsed_args.download_scenario, parsed_args.scenario_name)

    print_initial_info(upload_scenarios, download_scenarios, upload_random, download_random)

    setup_pf(parsed_args.ifname, parsed_args.download_pipe, parsed_args.upload_pipe)

    threads = [
        threading.Thread(target=run_direction, args=("UPLOAD", parsed_args.upload_pipe, upload_scenarios, upload_random), daemon=True),
        threading.Thread(target=run_direction, args=("DOWNLOAD", parsed_args.download_pipe, download_scenarios, download_random), daemon=True),
    ]

    for t in threads:
        t.start()

    try:
        while any(t.is_alive() for t in threads):
            for t in threads:
                t.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\nInterrupted — stopping and cleaning up...")
        stop_event.set()
        for t in threads:
            t.join(timeout=5)
        clear_pipe(parsed_args.download_pipe)
        clear_pipe(parsed_args.upload_pipe)
        teardown_pf()
        sys.exit(0)


if __name__ == "__main__":
    main()