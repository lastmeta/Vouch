// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "openzeppelin/token/ERC20/IERC20.sol";
import {IERC20Errors} from "openzeppelin/interfaces/draft-IERC6093.sol";
import {Vouch} from "../src/Vouch.sol";
import {TestUSDC} from "../script/TestUSDC.sol";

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

/// A stand-in for a contract that one day decides who is paid by rules of its own, not Vouch's
/// key (prime 12-15 05:25): named publisher, it posts a one-leaf root owing itself in all what it
/// pays, claims it and pays by its rule, here an even split. A real one's first root also carries
/// the leaves its predecessor posted, as owed never falls and each claim is against the newest root.
contract PayRules {
    Vouch immutable v;
    address[] to;
    uint256 total;

    constructor(Vouch v_, address[] memory to_) {
        v = v_;
        to = to_;
    }

    function accept() external {
        v.acceptPublisher();
    }

    function payOut(uint256 more) external {
        total += more;
        v.publish(keccak256(bytes.concat(keccak256(abi.encode(address(this), total)))), total, v.minted(), v.burned());
        v.claim(address(this), total, new bytes32[](0));
        for (uint256 i; i < to.length; i++) {
            v.transfer(to[i], more / to.length);
        }
    }
}

contract VouchTest is Test {
    uint256 constant V = 1e6; // a VOUCH in units
    uint256 constant USD = 1e6; // a dollar in the asset's units

    TestUSDC usd;
    Vouch v;
    address pub = makeAddr("publisher");
    address alice = makeAddr("alice");
    address bob = makeAddr("bob");
    bytes32 constant ALICE = bytes32(uint256(0xa11ce));

    function setUp() public {
        usd = new TestUSDC();
        v = fresh();
        buy(alice, 0, 25 * USD); // 500 VOUCH, the first on the line: R = S²/D
        assertEq(v.balanceOf(alice), 500 * V);
    }

    /// A Vouch with nothing bought, alice and bob each holding a million dollars it may draw on.
    function fresh() internal returns (Vouch w) {
        w = new Vouch(IERC20(address(usd)), pub);
        address[2] memory people = [alice, bob];
        for (uint256 i; i < 2; i++) {
            usd.mint(people[i], 1_000_000 * USD);
            vm.prank(people[i]);
            usd.approve(address(w), type(uint256).max);
        }
    }

    function buy(address who, bytes32 identity, uint256 spend) internal returns (uint256 gained, uint256 cost) {
        vm.prank(who);
        return v.buy(identity, spend, 0);
    }

    function sell(address who, uint256 units) internal returns (uint256) {
        vm.prank(who);
        return v.sell(units, 0);
    }

    function deposit(address who, uint256 n) internal {
        vm.prank(who);
        v.deposit(ALICE, n);
    }

    function publish(bytes32 root, uint256 owed, uint256 minted, uint256 burned) internal {
        vm.prank(pub);
        v.publish(root, owed, minted, burned);
    }

    function test_token() public {
        assertEq(v.name(), "Vouch");
        assertEq(v.symbol(), "VOUCH");
        assertEq(v.decimals(), 6);
        assertEq(address(v.asset()), address(usd));
        Vouch w = fresh();
        assertEq(w.totalSupply(), 0); // no one holds any at deploy
        assertEq(w.reserve(), 0);
        assertEq(w.price(), 0); // its price from zero
    }

    function test_constructorRefuses() public {
        vm.expectRevert(Vouch.BadInput.selector);
        new Vouch(IERC20(address(0)), pub);
        vm.expectRevert(Vouch.BadInput.selector);
        new Vouch(IERC20(address(usd)), address(0));
    }

    /// Coined's line with no virtual reserve: $100 from nothing buys 1,000 VOUCH, and four
    /// times the money in doubles the price.
    function test_buyFromNothingIsCoinedsLineWithoutItsCushion() public {
        v = fresh();
        vm.expectEmit(address(v));
        emit Vouch.Bought(bob, 0, 100 * USD, 1000 * V, 100 * USD, 1000 * V);
        (uint256 gained, uint256 cost) = buy(bob, 0, 100 * USD);
        assertEq(gained, 1000 * V);
        assertEq(cost, 100 * USD);
        assertEq(v.price(), USD / 5); // 2R/S: $0.20 a VOUCH
        buy(bob, 0, 300 * USD);
        assertEq(v.totalSupply(), 2000 * V);
        assertEq(v.price(), 2 * USD / 5);
        assertEq(usd.balanceOf(address(v)), 400 * USD);
        assertEq(v.reserve(), 400 * USD);
    }

    function test_buyTakesOnlyWhatItCosts() public {
        uint256 before = usd.balanceOf(bob);
        (uint256 gained, uint256 cost) = buy(bob, 0, 7 * USD + 1);
        assertLe(cost, 7 * USD + 1);
        assertEq(before - usd.balanceOf(bob), cost);
        assertEq(v.balanceOf(bob), gained);
        assertEq(usd.balanceOf(address(v)), v.reserve());
    }

    function test_quotesAreWhatTradesDo() public {
        (uint256 gained, uint256 cost) = v.quoteBuy(10 * USD);
        (uint256 g, uint256 c) = buy(bob, 0, 10 * USD);
        assertEq(g, gained);
        assertEq(c, cost);
        uint256 paid = v.quoteSell(g);
        assertEq(sell(bob, g), paid);
        uint256 all = v.totalSupply();
        vm.expectRevert(Vouch.BadInput.selector);
        v.quoteSell(all + 1);
    }

    /// With an identity, a buy goes into the bank for it: a deposit the ledger credits.
    function test_buyIntoTheBankIsADeposit() public {
        (uint256 gained,) = v.quoteBuy(10 * USD);
        vm.expectEmit(address(v));
        emit Vouch.Deposited(ALICE, bob, gained);
        buy(bob, ALICE, 10 * USD);
        assertEq(v.balanceOf(address(v)), gained);
        assertEq(v.balanceOf(bob), 0);
        assertEq(v.deposited(), gained);
    }

    function test_buyRefuses() public {
        vm.startPrank(bob);
        vm.expectRevert(Vouch.BadInput.selector);
        v.buy(0, 0, 0);
        (uint256 gained,) = v.quoteBuy(10 * USD);
        vm.expectRevert(Vouch.Slippage.selector);
        v.buy(0, 10 * USD, gained + 1);
        usd.approve(address(v), 0);
        vm.expectRevert("ERC20: transfer amount exceeds allowance");
        v.buy(0, 10 * USD, 0);
    }

    /// A sale keeps R/S²: selling half of all VOUCH leaves a quarter of R.
    function test_sellPaysTheCurve() public {
        uint256 before = usd.balanceOf(alice);
        vm.expectEmit(address(v));
        emit Vouch.Sold(alice, 250 * V, 18_750_000, 6_250_000, 250 * V);
        assertEq(sell(alice, 250 * V), 18_750_000);
        assertEq(sell(alice, 250 * V), 6_250_000); // the last of it: all of R
        assertEq(usd.balanceOf(alice) - before, 25 * USD);
        assertEq(v.reserve(), 0);
        assertEq(v.totalSupply(), 0);
        assertEq(v.price(), 0);
        (uint256 gained,) = buy(bob, 0, 100 * USD); // the line again from nothing
        assertEq(gained, 1000 * V);
    }

    function test_sellRefuses() public {
        vm.startPrank(alice);
        vm.expectRevert(Vouch.BadInput.selector);
        v.sell(0, 0);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientBalance.selector, alice, 500 * V, 501 * V)
        );
        v.sell(501 * V, 0);
        uint256 paid = v.quoteSell(100 * V);
        vm.expectRevert(Vouch.Slippage.selector);
        v.sell(100 * V, paid + 1);
    }

    /// A burn takes VOUCH out and leaves its dollars in R, so it raises the price, and the
    /// holders' sales take those dollars: none is stranded.
    function test_aBurnRaisesThePrice() public {
        deposit(alice, 100 * V);
        uint256 price = v.price();
        uint256 unburned = v.quoteSell(400 * V);
        assertEq(unburned, 24 * USD); // R·(1 - (100/500)²)
        publish(Tree.leaf(alice, 50 * V), 50 * V, 0, 50 * V);
        assertEq(v.totalSupply(), 450 * V);
        assertGt(v.price(), price);
        assertEq(sell(alice, 400 * V), 24_691_358); // R·(1 - (50/450)²), not 24
        vm.prank(alice);
        v.claim(alice, 50 * V, new bytes32[](0)); // 50 owed, one leaf
        assertEq(sell(alice, 50 * V), 308_642); // the rest of R
        assertEq(v.reserve(), 0);
    }

    /// New VOUCH never passes what was burned, so there is never more than was bought.
    function test_mintsOnlyWithinWhatWasBurned() public {
        deposit(alice, 100 * V);
        publish(0, 0, 10 * V, 10 * V);
        assertEq(v.totalSupply(), 500 * V);
        vm.prank(pub);
        vm.expectRevert(abi.encodeWithSelector(Vouch.PastBurned.selector, 21 * V, 20 * V));
        v.publish(0, 0, 21 * V, 20 * V);
        publish(0, 0, 20 * V, 30 * V);
        assertEq(v.totalSupply(), 490 * V);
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

    function test_burns() public {
        deposit(alice, 200 * V);
        publish(0, 0, 0, 20 * V);
        assertEq(v.balanceOf(address(v)), 180 * V);
        assertEq(v.totalSupply(), 480 * V);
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
        vm.expectRevert(abi.encodeWithSelector(Vouch.Unbacked.selector, 241 * V, 240 * V));
        v.publish(0, 161 * V, 40 * V, 80 * V);
        vm.expectRevert(abi.encodeWithSelector(Vouch.Unbacked.selector, 201 * V, 200 * V));
        v.publish(0, 0, 0, 201 * V); // burns more than it holds
        v.publish(0, 160 * V, 40 * V, 80 * V);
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

    /// Slither's missing-zero-check on namePublisher (slither.db.json): address(0) cancels.
    function test_namingNoOneCancels() public {
        vm.prank(pub);
        v.namePublisher(bob);
        vm.prank(pub);
        v.namePublisher(address(0));
        vm.prank(bob);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.acceptPublisher();
        vm.prank(address(0));
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.acceptPublisher();
        assertEq(v.publisher(), pub);
    }

    /// Who is paid can be decided by a contract's rules (prime 12-15 05:25): the publisher role
    /// goes to any address that accepts it, a contract too, Vouch.sol unchanged.
    function test_aContractCanDecideWhoIsPaid() public {
        address[] memory to = new address[](2);
        (to[0], to[1]) = (alice, bob);
        PayRules rules = new PayRules(v, to);
        vm.prank(pub);
        v.namePublisher(address(rules));
        rules.accept();
        assertEq(v.publisher(), address(rules));

        deposit(alice, 200 * V); // alice keeps 300 of her 500, 200 in the bank
        rules.payOut(200 * V);
        assertEq(v.balanceOf(alice), 400 * V);
        assertEq(v.balanceOf(bob), 100 * V);
        deposit(alice, 40 * V);
        rules.payOut(40 * V); // the next root owes it 240 in all, 40 of it new
        assertEq(v.balanceOf(alice), 380 * V);
        assertEq(v.balanceOf(bob), 120 * V);
        assertEq(v.balanceOf(address(v)), 0);

        vm.prank(pub);
        vm.expectRevert(Vouch.Unauthorized.selector);
        v.publish(0, 0, 0, 0); // Vouch's key decides no longer
    }

    /// A buy sold straight back never pays more than it cost, whatever was burned before it.
    function testFuzz_aRoundTripNeverGains(uint256 spend, uint256 burn) public {
        deposit(alice, 100 * V);
        publish(0, 0, 0, bound(burn, 0, 100 * V));
        spend = bound(spend, 1, 1e12 * USD);
        usd.mint(bob, spend);
        (uint256 gained, uint256 cost) = buy(bob, 0, spend);
        assertLe(sell(bob, gained), cost);
    }
}

/// Buys, sales, deposits, roots and claims in any order, each root owing one address all it may.
contract Handler is Test {
    Vouch public v;
    TestUSDC usd;
    address pub;
    address[3] people;
    uint256 public paid; // claimed in all
    uint256 public bought; // VOUCH in all
    uint256 public sold;

    constructor(Vouch v_, TestUSDC usd_, address pub_) {
        (v, usd, pub) = (v_, usd_, pub_);
        for (uint256 i; i < 3; i++) {
            people[i] = address(uint160(0xb0b + i));
            usd.mint(people[i], 1e18);
            vm.prank(people[i]);
            usd.approve(address(v), type(uint256).max);
        }
    }

    function buy(uint256 who, uint256 spend, bool intoBank) external {
        spend = bound(spend, 1, 1e12);
        (uint256 gained,) = v.quoteBuy(spend);
        if (gained == 0) return;
        vm.prank(people[who % 3]);
        v.buy(intoBank ? bytes32(uint256(1)) : bytes32(0), spend, gained);
        bought += gained;
    }

    function sell(uint256 who, uint256 units) external {
        address a = people[who % 3];
        if (v.balanceOf(a) == 0) return;
        units = bound(units, 1, v.balanceOf(a));
        vm.prank(a);
        v.sell(units, 0);
        sold += units;
    }

    function deposit(uint256 who, uint256 n) external {
        address a = people[who % 3];
        if (v.balanceOf(a) == 0) return;
        n = bound(n, 1, v.balanceOf(a));
        vm.prank(a);
        v.deposit(bytes32(uint256(1)), n);
    }

    function publish(uint256 who, uint256 mint, uint256 burn) external {
        // burned at most what keeps the last root's owed covered, minted within it
        uint256 burned = bound(burn, v.burned(), v.deposited() + v.minted() - v.owed());
        uint256 minted = bound(mint, v.minted(), burned);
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
    TestUSDC usd;
    Handler h;

    function setUp() public {
        address pub = makeAddr("publisher");
        usd = new TestUSDC();
        v = new Vouch(IERC20(address(usd)), pub);
        h = new Handler(v, usd, pub);
        targetContract(address(h));
    }

    /// The bank holds what came in less what went out, and covers all it still owes.
    function invariant_bankBalances() public view {
        uint256 held = v.balanceOf(address(v));
        assertEq(held, v.deposited() + v.minted() - v.burned() - h.paid());
        assertGe(held + h.paid(), v.owed());
    }

    /// VOUCH in existence is what was bought, less what was sold, and minted within what was burned.
    function invariant_supplyIsWhatWasBought() public view {
        assertEq(v.totalSupply() + h.sold() + v.burned(), h.bought() + v.minted());
        assertLe(v.minted(), v.burned());
    }

    /// The asset it holds is R, and selling every VOUCH pays all of it.
    function invariant_everyoneCanSellOut() public view {
        assertEq(usd.balanceOf(address(v)), v.reserve());
        if (v.totalSupply() > 0) assertEq(v.quoteSell(v.totalSupply()), v.reserve());
    }
}
