from InquirerPy import inquirer
def select_scenarios(scenarios):
    """
    Presents a TUI for the user to select upload and download scenarios.
    Returns two lists: selected upload scenarios and selected download scenarios.
    """
    scenario_names = [scenario["name"] for scenario in scenarios]

    upload_selection = inquirer.checkbox(
        message="Select upload scenarios (use space to select, enter to confirm):",
        choices=scenario_names,
        instruction="(Press space to select, enter to confirm)",
    ).execute()

    download_selection = inquirer.checkbox(
        message="Select download scenarios (use space to select, enter to confirm):",
        choices=scenario_names,
        instruction="(Press space to select, enter to confirm)",
    ).execute()

    # Filter the original scenarios based on the selected names
    selected_upload_scenarios = [s for s in scenarios if s["name"] in upload_selection]
    selected_download_scenarios = [s for s in scenarios if s["name"] in download_selection]

    return selected_upload_scenarios, selected_download_scenarios
    