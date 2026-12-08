// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {IERC20Errors} from "openzeppelin/interfaces/draft-IERC6093.sol";
import {Vouch} from "../src/Vouch.sol";

/// Merkle leaves and roots as OpenZeppelin's StandardMerkleTree makes them: a leaf is the
/// double-hashed abi.encode(address, uint256), a pair hashed in sorted order.
library Tree {
    function leaf(address a, uint256 n) internal pure returns (bytes32) {
        return keccak256(bytes.concat(keccak256(abi.encode(a, n))));
    }

    function pair(bytes32 x, bytes32 y) internal pure returns (bytes32) {
        return x < y ? keccak256(abi.encode(x, y)) : keccak256(abi.encode(y, x));
    }
}

contract VouchTest is Test {
    uint256 constant V = 1e6; // a VOUCH in units
    uint256 constant T0 = 1_765_000_000; // 2025-12-06, mid-day UTC

    Vouch v;
    address pub = makeAddr("publisher");
    address treasury = makeAddr("treasury");
    address alice = makeAddr("alice");
    address bob = makeAddr("bob");
    bytes32 constant ALICE = bytes32(uint256(0xa11ce));

    function setUp() public {
        vm.warp(T0);
        v = new Vouch(1000 * V, 1_000_000 * V, 100_000 * V, treasury, pub);
        vm.prank(treasury);
        v.transfer(alice, 500 * V);
    }

    function deposit(address who, uint256 n) internal {
        vm.prank(who);
        v.deposit(ALICE, n);
    }

    function publish(bytes32 root, uint256 owed, uint256 minted, uint256 burned) internal {
        vm.prank(pub);
        v.publish(root, owed, minted, burned);
    }

    function test_token() public view {
        assertEq(v.name(), "Vouch");
        assertEq(v.symbol(), "VOUCH");
        assertEq(v.decimals(), 6);
        assertEq(v.totalSupply(), 100_000 * V);
        assertEq(v.balanceOf(treasury), 99_500 * V);
        assertEq(v.firstDay(), T0 / 1 days);
    }

    function test_constructorRefuses() public {
        vm.expectRevert(Vouch.BadInput.selector);
        new Vouch(1000 * V, 10 * V, 11 * V, treasury, pub); // reserve past the cap
        vm.expectRevert(Vouch.BadInput.selector);
        new Vouch(1000 * V, 10 * V, 0, treasury, address(0));
    }

    function test_deposit() public {
        vm.expectEmit(address(v));
        emit Vouch.Deposited(ALICE, alice, 200 * V);
        deposit(alice, 200 * V);
        assertEq(v.balanceOf(address(v)), 200 * V);
        assertEq(v.balanceOf(alice), 300 * V);
        assertEq(v.deposited(), 200 * V);
    }

    function test_depositRefuses() public {
        vm.startPrank(alice);
        vm.expectRevert(Vouch.BadInput.selector);
        v.deposit(ALICE, 0);
        vm.expectRevert(Vouch.BadInput.selector);
        v.deposit(bytes32(0), 1);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientBalance.selector, alice, 500 * V, 501 * V)
        );
        v.deposit(ALICE, 501 * V);
    }

    /// VOUCH sent to the bank but not deposited would be credited to no one.
    function test_transferToBankRefused() public {
        vm.startPrank(alice);
        vm.expectRevert(Vouch.NotDeposited.selector);
        v.transfer(address(v), 1);
        v.approve(bob, 1);
        vm.stopPrank();
        vm.prank(bob);
        vm.expectRevert(Vouch.NotDeposited.selector);
        v.transferFrom(alice, address(v), 1);
    }

    function test_mintsWithinTheEmissionCarried() public {
        assertEq(v.mintable(), 1000 * V); // the first day's
        publish(0, 0, 600 * V, 0);
        assertEq(v.balanceOf(address(v)), 600 * V);
        assertEq(v.totalSupply(), 100_600 * V);
        assertEq(v.mintable(), 400 * V);
        vm.warp(T0 + 2 days);
        assertEq(v.mintable(), 2400 * V); // the 400 not minted carried, two days more
        vm.prank(pub);
        vm.expectRevert(abi.encodeWithSelector(Vouch.PastEmission.selector, 2401 * V, 2400 * V));
        v.publish(0, 0, 3001 * V, 0);
        publish(0, 0, 3000 * V, 0);
        assertEq(v.mintable(), 0);
    }

    function test_mintsWithinTheCap() public {
        Vouch small = new Vouch(1000 * V, 1500 * V, 100 * V, treasury, pub);
        vm.warp(T0 + 5 days);
        assertEq(small.mintable(), 1400 * V); // the cap less the reserve, not 6,000
        vm.prank(pub);
        vm.expectRevert(abi.encodeWithSelector(Vouch.PastEmission.selector, 1401 * V, 1400 * V));
        small.publish(0, 0, 1401 * V, 0);
    }

    function test_burns() public {
        deposit(alice, 200 * V);
        publish(0, 0, 0, 20 * V);
        assertEq(v.balanceOf(address(v)), 180 * V);
        assertEq(v.totalSupply(), 99_980 * V);
        assertEq(v.burned(), 20 * V);
    }

    function test_refusesTotalsThatFall() public {
        deposit(alice, 200 * V);
        publish(0, 50 * V, 10 * V, 10 * V);
        vm.startPrank(pub);
        vm.expectRevert(Vouch.Fell.selector);
        v.publish(0, 49 * V, 10 * V, 10 * V);
        vm.expectRevert(Vouch.Fell.selector);
        v.publish(0, 50 * V, 9 * V, 10 * V);
        vm.expectRevert(Vouch.Fell.selector);
        v.publish(0, 50 * V, 10 * V, 9 * V);
    }

    /// What the bank burns and owes is never more than came in, deposited and minted.
    function test_refusesARootUnbacked() public {
        deposit(alice, 200 * V);
        vm.startPrank(pub);
        vm.expectRevert(abi.encodeWithSelector(Vouch.Unbacked.selector, 301 * V, 300 * V));
        v.publish(0, 261 * V, 100 * V, 40 * V);
        vm.expectRevert(abi.encodeWithSelector(Vouch.Unbacked.selector, 201 * V, 200 * V));
        v.publish(0, 0, 0, 201 * V); // burns more than it holds
        v.publish(0, 260 * V, 100 * V, 40 * V);
    }

    function test_onlyThePublisherPublishes() public {
        vm.prank(alice);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.publish(0, 0, 0, 0);
    }

    function test_claimsWhatTheRootAddsToWhatWasClaimed() public {
        deposit(alice, 200 * V);
        bytes32 a = Tree.leaf(alice, 150 * V);
        bytes32 b = Tree.leaf(bob, 50 * V);
        publish(Tree.pair(a, b), 200 * V, 0, 0);
        bytes32[] memory proof = new bytes32[](1);

        proof[0] = b;
        vm.expectEmit(address(v));
        emit Vouch.Claimed(alice, 150 * V, 150 * V);
        v.claim(alice, 150 * V, proof); // anyone may claim for alice; it goes to alice
        assertEq(v.balanceOf(alice), 450 * V);
        vm.expectRevert(Vouch.NothingToClaim.selector);
        v.claim(alice, 150 * V, proof);
        vm.expectRevert(Vouch.InvalidProof.selector);
        v.claim(alice, 151 * V, proof);

        proof[0] = a;
        vm.prank(bob);
        v.claim(bob, 50 * V, proof);
        assertEq(v.balanceOf(bob), 50 * V);
        assertEq(v.balanceOf(address(v)), 0);

        deposit(alice, 30 * V); // the next root owes alice 30 more in all
        a = Tree.leaf(alice, 180 * V);
        publish(Tree.pair(a, b), 230 * V, 0, 0);
        proof[0] = b;
        v.claim(alice, 180 * V, proof);
        assertEq(v.balanceOf(alice), 450 * V);
        assertEq(v.claimed(alice), 180 * V);
    }

    function test_publisherHandedOnInTwoSteps() public {
        vm.prank(alice);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.namePublisher(alice);
        vm.prank(pub);
        v.namePublisher(bob);
        assertEq(v.publisher(), pub); // not till bob accepts
        vm.prank(alice);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.acceptPublisher();
        vm.prank(bob);
        v.acceptPublisher();
        assertEq(v.publisher(), bob);
        assertEq(v.pendingPublisher(), address(0));
        vm.prank(pub);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.publish(0, 0, 0, 0);
    }
}

/// Deposits, roots and claims in any order, each root owing one address all it may.
contract Handler is Test {
    Vouch public v;
    address pub;
    address[3] people;
    uint256 public paid; // claimed in all

    constructor(Vouch v_, address pub_, address treasury) {
        v = v_;
        pub = pub_;
        for (uint256 i; i < 3; i++) {
            people[i] = address(uint160(0xb0b + i));
            vm.prank(treasury);
            v.transfer(people[i], 10_000e6);
        }
    }

    function deposit(uint256 who, uint256 n) external {
        address a = people[who % 3];
        if (v.balanceOf(a) == 0) return;
        n = bound(n, 1, v.balanceOf(a));
        vm.prank(a);
        v.deposit(bytes32(uint256(1)), n);
    }

    function publish(uint256 who, uint256 mint, uint256 burn, uint256 days_) external {
        vm.warp(block.timestamp + bound(days_, 0, 3) * 1 days);
        uint256 minted = v.minted() + bound(mint, 0, v.mintable());
        // burned at most what keeps the last root's owed covered
        uint256 burned = bound(burn, v.burned(), v.deposited() + minted - v.owed());
        address a = people[who % 3];
        uint256 owed = v.deposited() + minted - burned; // all it may: all the bank holds owed
        uint256 total = v.claimed(a) + owed - paid; // one leaf: all not yet paid, to one address
        vm.prank(pub);
        v.publish(Tree.leaf(a, total), owed, minted, burned);
        last = a;
        lastTotal = total;
    }

    address public last;
    uint256 public lastTotal;

    function claim() external {
        if (last == address(0) || lastTotal <= v.claimed(last)) return;
        uint256 before = v.claimed(last);
        v.claim(last, lastTotal, new bytes32[](0));
        paid += lastTotal - before;
    }
}

contract VouchInvariant is Test {
    Vouch v;
    Handler h;

    function setUp() public {
        vm.warp(1_765_000_000);
        address pub = makeAddr("publisher");
        address treasury = makeAddr("treasury");
        v = new Vouch(1000e6, 1_000_000e6, 100_000e6, treasury, pub);
        h = new Handler(v, pub, treasury);
        targetContract(address(h));
    }

    /// The bank holds what came in less what went out, and covers all it still owes.
    function invariant_bankBalances() public view {
        uint256 held = v.balanceOf(address(v));
        assertEq(held, v.deposited() + v.minted() - v.burned() - h.paid());
        assertGe(held + h.paid(), v.owed());
        assertEq(v.totalSupply(), 100_000e6 + v.minted() - v.burned());
        assertLe(v.minted(), 1000e6 * (block.timestamp / 1 days - v.firstDay() + 1));
    }
}
