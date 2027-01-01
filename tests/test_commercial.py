"""Tests for commercial account discovery, marking and multi-contract routing."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import uuid4

import pytest
from iec_api.models.device import Devices

from custom_components.iec.commons import (
    IecEntityType,
    get_device_info,
    is_commercial_account,
)
from custom_components.iec.config_flow import (
    _build_bp_number_to_contract,
    _filter_commercial_bp_numbers,
    _store_commercial_bp_numbers,
)
from custom_components.iec.const import (
    ATTRIBUTES_DICT_NAME,
    CONF_COMMERCIAL_BP_NUMBERS,
    CONTRACT_DICT_NAME,
    DOMAIN,
    IS_COMMERCIAL_ATTR_NAME,
)
from custom_components.iec.coordinator import IecApiCoordinator
from custom_components.iec.data_fetcher import IecDataFetcher


def _account(
    bp_number: str,
    *,
    account_type: int = 1,
    bp_type: int = 1,
    is_active_account: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        bp_number=bp_number,
        account_type=account_type,
        bp_type=bp_type,
        is_active_account=is_active_account,
    )


def _contract(contract_id: int, address: str, *, status: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        contract_id=str(contract_id),
        address=address,
        status=status,
    )


class TestCommercialAccountClassification:
    @pytest.mark.parametrize(
        ("account", "expected"),
        [
            (_account("222", account_type=3, bp_type=1), True),
            (_account("222", account_type=1, bp_type=5), True),
            (_account("222", account_type=3, bp_type=5), True),
            (_account("111", account_type=1, bp_type=1), False),
            (
                _account(
                    "222",
                    account_type=3,
                    bp_type=5,
                    is_active_account=False,
                ),
                False,
            ),
            (None, False),
            (
                {
                    "account_type": 3,
                    "bp_type": 1,
                    "is_active_account": True,
                },
                True,
            ),
        ],
    )
    def test_is_commercial_account(self, account, expected):
        assert is_commercial_account(account) is expected

    def test_device_info_marks_contract_and_meter_as_commercial(self):
        contract_info = get_device_info(
            "123", None, IecEntityType.CONTRACT, is_commercial=True
        )
        assert contract_info["name"] == "IEC Contract [123] (Commercial)"
        assert contract_info["identifiers"] == {(DOMAIN, "123")}

        meter_info = get_device_info(
            "123",
            "456",
            IecEntityType.METER,
            is_shared=True,
            is_commercial=True,
        )
        assert meter_info["name"] == "IEC Meter [456] (Shared Commercial)"
        assert meter_info["identifiers"] == {(DOMAIN, "123_456")}


class TestCommercialAccountDiscovery:
    @pytest.mark.asyncio
    async def test_discovers_private_and_commercial_customer_accounts_without_masa(self):
        client = MagicMock()
        client.get_customer = AsyncMock(
            return_value=SimpleNamespace(
                bp_number="111",
                accounts=[
                    _account("111"),
                    _account("222", account_type=3, bp_type=5),
                ],
            )
        )
        client.get_masa_contact_account_user_profile = AsyncMock(
            side_effect=RuntimeError("Masa profile unavailable")
        )

        async def contracts_for_bp(bp_number: str):
            if bp_number == "111":
                return [_contract(100, "Private 1"), _contract(101, "Inactive", status=0)]
            if bp_number == "222":
                return [_contract(200, "Company HQ"), _contract(201, "Plant")]
            raise AssertionError(f"Unexpected BP lookup: {bp_number}")

        client.get_contracts = AsyncMock(side_effect=contracts_for_bp)

        mapping, labels, commercial_bps = await _build_bp_number_to_contract(client)

        assert mapping == {"111": [100], "222": [200, 201]}
        assert labels["100"] == "Contract 100 - Private 1"
        assert labels["200"] == "Contract 200 - Company HQ"
        assert commercial_bps == {"222"}
        assert client.get_contracts.await_args_list == [call("111"), call("222")]

    @pytest.mark.asyncio
    async def test_shared_connection_classifies_mobile_account_as_commercial(self):
        client = MagicMock()
        client.get_customer = AsyncMock(
            return_value=SimpleNamespace(
                bp_number="111",
                accounts=[_account("111")],
            )
        )
        connection = SimpleNamespace(
            contract=SimpleNamespace(
                contract_acc_number_in_shoval="333",
                site=SimpleNamespace(full_address="Shared 3"),
            ),
            account=SimpleNamespace(id=uuid4()),
            part_connection_code=2,
        )
        client.get_masa_contact_account_user_profile = AsyncMock(
            return_value=SimpleNamespace(
                accounts=[],
                connection_between_contact_and_contract=[connection],
            )
        )
        client.get_contracts = AsyncMock(return_value=[])
        client.get_customer_mobile = AsyncMock(
            return_value=SimpleNamespace(
                customer=SimpleNamespace(
                    bp_number="444",
                    accounts=[
                        _account("444", account_type=3, bp_type=5),
                    ],
                )
            )
        )

        mapping, labels, commercial_bps = await _build_bp_number_to_contract(client)

        assert mapping == {"444": [333]}
        assert labels["333"] == "Contract 333 - Shared 3"
        assert commercial_bps == {"444"}
        client.get_customer_mobile.assert_awaited_once_with("333")

    def test_commercial_bps_are_filtered_and_persisted_only_for_selected_contracts(self):
        mapping = {"111": [100], "222": [200]}
        filtered = _filter_commercial_bp_numbers({"222", "999"}, mapping)
        assert filtered == ["222"]

        data = {}
        _store_commercial_bp_numbers(data, filtered)
        assert data == {CONF_COMMERCIAL_BP_NUMBERS: ["222"]}

        _store_commercial_bp_numbers(data, [])
        assert CONF_COMMERCIAL_BP_NUMBERS not in data


class TestCoordinatorCommercialSupport:
    @pytest.mark.asyncio
    async def test_legacy_entry_discovers_and_persists_commercial_bps(self):
        coordinator = object.__new__(IecApiCoordinator)
        coordinator.hass = MagicMock()
        coordinator._config_entry = MagicMock()
        coordinator.config_entry = coordinator._config_entry
        coordinator._entry_data = {}
        coordinator._bp_number = None
        coordinator._bp_number_to_contract = {}
        coordinator._commercial_bp_numbers = set()
        coordinator._customer_account_bp_numbers = set()
        coordinator._customer_accounts_loaded = False
        coordinator.api = MagicMock()
        coordinator.api.get_customer = AsyncMock(
            return_value=SimpleNamespace(
                bp_number="111",
                accounts=[
                    _account("111"),
                    _account("222", account_type=3, bp_type=5),
                ],
            )
        )

        await coordinator._load_customer_accounts()
        await coordinator._load_customer_accounts()

        assert coordinator._customer_accounts_loaded is True
        assert coordinator._customer_account_bp_numbers == {"111", "222"}
        assert coordinator._commercial_bp_numbers == {"222"}
        assert coordinator._bp_number == "111"
        assert coordinator._entry_data[CONF_COMMERCIAL_BP_NUMBERS] == ["222"]
        coordinator.hass.config_entries.async_update_entry.assert_called_once_with(
            entry=coordinator._config_entry,
            data={CONF_COMMERCIAL_BP_NUMBERS: ["222"]},
        )
        coordinator.api.get_customer.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_data_routes_each_contract_to_its_bp_and_marks_commercial(self):
        coordinator = object.__new__(IecApiCoordinator)
        coordinator.hass = MagicMock()
        coordinator.config_entry = MagicMock()
        coordinator.config_entry.async_create_background_task = MagicMock(
            side_effect=lambda _hass, coro, **kwargs: coro
        )
        coordinator._contract_ids = [200, 100]
        coordinator._bp_number = None
        coordinator._bp_number_to_contract = {"222": [200], "111": [100]}
        coordinator._commercial_bp_numbers = {"222"}
        coordinator._shared_contract_ids = set()
        contracts = {
            200: SimpleNamespace(smart_meter=False, from_private_producer=False),
            100: SimpleNamespace(smart_meter=False, from_private_producer=False),
        }
        coordinator._load_selected_contracts = AsyncMock(return_value=contracts)
        coordinator._load_contract_account_mapping = AsyncMock()
        coordinator._resolve_bp_number_for_contract = AsyncMock(
            side_effect=lambda contract_id: "222" if contract_id == 200 else "111"
        )
        coordinator.api = MagicMock()
        coordinator.api.get_token = MagicMock(
            return_value=SimpleNamespace(access_token="token")
        )
        coordinator.api.get_billing_invoices = AsyncMock(return_value=None)
        coordinator._fetcher = MagicMock()
        coordinator._fetcher._get_kwh_tariff = AsyncMock(return_value=0.5)
        coordinator._fetcher._get_kva_tariff = AsyncMock(return_value=0.2)
        coordinator._fetcher.clear_per_cycle_caches = MagicMock()

        with (
            patch(
                "custom_components.iec.coordinator.insert_statistics",
                new=AsyncMock(),
            ),
            patch(
                "custom_components.iec.coordinator.jwt.decode",
                return_value={"iat": 1, "exp": 2},
            ),
        ):
            data = await coordinator._update_data()

        coordinator.api.get_billing_invoices.assert_has_awaits(
            [call("222", "200"), call("111", "100")]
        )
        assert (
            data["200"][ATTRIBUTES_DICT_NAME][IS_COMMERCIAL_ATTR_NAME] is True
        )
        assert (
            data["100"][ATTRIBUTES_DICT_NAME][IS_COMMERCIAL_ATTR_NAME] is False
        )
        assert data["200"][CONTRACT_DICT_NAME] is contracts[200]
        assert data["100"][CONTRACT_DICT_NAME] is contracts[100]
        coordinator._fetcher.clear_per_cycle_caches.assert_called_once()


class TestDataFetcherContractRouting:
    @pytest.mark.asyncio
    async def test_get_devices_by_device_id_passes_contract_and_caches_per_contract(self):
        api = MagicMock()
        first_device = MagicMock(spec=Devices)
        second_device = MagicMock(spec=Devices)
        api.get_device_by_device_id = AsyncMock(
            side_effect=[first_device, second_device]
        )
        fetcher = object.__new__(IecDataFetcher)
        fetcher.api = api
        fetcher._devices_by_meter_id = {}

        async def passthrough(coro):
            return await coro

        fetcher._api_call = passthrough

        assert await fetcher._get_devices_by_device_id(200, "999") is first_device
        assert await fetcher._get_devices_by_device_id(200, "999") is first_device
        assert await fetcher._get_devices_by_device_id(300, "999") is second_device

        api.get_device_by_device_id.assert_has_awaits(
            [call("999", "200"), call("999", "300")]
        )

    def test_clear_per_cycle_caches_clears_device_cache(self):
        fetcher = object.__new__(IecDataFetcher)
        fetcher._devices_by_meter_id = {(200, "999"): MagicMock(spec=Devices)}

        fetcher.clear_per_cycle_caches()

        assert fetcher._devices_by_meter_id == {}
