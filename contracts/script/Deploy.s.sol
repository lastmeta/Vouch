// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Script, console2} from "forge-std/Script.sol";
import {IERC20} from "openzeppelin/token/ERC20/IERC20.sol";
import {Vouch} from "../src/Vouch.sol";
import {TestUSDC} from "./TestUSDC.sol";

/// Deploy Vouch: VOUCH_ASSET, what VOUCH is bought with (USDC where money is real), and
/// VOUCH_PUBLISHER, the address that posts the ledger's roots. On a local chain (31337)
/// without VOUCH_ASSET it deploys a TestUSDC first; anywhere else VOUCH_ASSET is required.
contract Deploy is Script {
    function run() external returns (Vouch v) {
        address asset = vm.envOr("VOUCH_ASSET", address(0));
        require(asset != address(0) || block.chainid == 31337, "VOUCH_ASSET: the chain's USDC");
        vm.startBroadcast();
        if (asset == address(0)) {
            asset = address(new TestUSDC());
            console2.log("TestUSDC deployed at:", asset);
        }
        v = new Vouch(IERC20(asset), vm.envAddress("VOUCH_PUBLISHER"));
        vm.stopBroadcast();
        console2.log("Vouch deployed at:", address(v));
    }
}
