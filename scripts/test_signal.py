from proscout.core.schemas import BuyingSignal


def main() -> None:
    signal = BuyingSignal(
        company="ExampleCo",
        signal_type="hiring",
        trigger_reason="ExampleCo is hiring 10 account executives.",
    )
    print(signal.model_dump_json(indent=2))


if __name__ == "__main__":
    main()

