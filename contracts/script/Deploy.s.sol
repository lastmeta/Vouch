// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Script, console2} from "forge-std/Script.sol";
import {Vouch} from "../src/Vouch.sol";

/// Deploy Vouch with its supply from the environment, in units (micro-VOUCH):
/// VOUCH_EMISSION a day, VOUCH_CAP, VOUCH_RESERVE minted to VOUCH_RESERVE_TO, and
/// VOUCH_PUBLISHER, the address that posts the ledger's roots.
contract Deploy is Script {
    function run() external returns (Vouch v) {
        vm.startBroadcast();
        v = new Vouch(
            vm.envUint("VOUCH_EMISSION"),
            vm.envUint("VOUCH_CAP"),
            vm.envUint("VOUCH_RESERVE"),
            vm.envAddress("VOUCH_RESERVE_TO"),
            vm.envAddress("VOUCH_PUBLISHER")
        );
        vm.stopBroadcast();
        console2.log("Vouch deployed at:", address(v));
    }
}
