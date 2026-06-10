from proscout.database.models import Base


def main() -> None:
    print(f"Loaded metadata for {len(Base.metadata.tables)} tables.")
    print("Wire an SQLAlchemy engine here when database initialization is implemented.")


if __name__ == "__main__":
    main()

