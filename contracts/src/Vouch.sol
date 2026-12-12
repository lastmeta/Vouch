// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ERC20} from "openzeppelin/token/ERC20/ERC20.sol";
import {IERC20} from "openzeppelin/token/ERC20/IERC20.sol";
import {MerkleProof} from "openzeppelin/utils/cryptography/MerkleProof.sol";

/// @title Vouch
/// @notice VOUCH, Vouch's token, and the bank that holds the ledger's VOUCH
///         (docs/design/ECONOMICS.md, "VOUCH"). No one holds any at deploy: VOUCH
///         is bought from this contract for its asset (USDC) and sold back to it.
///         The ledger's VOUCH sits here while its moves are Nostr events the
///         ledger reads: it comes in by deposit or a buy into the bank, new VOUCH
///         is minted within what the ledger burned, and it goes out by claims
///         against the publisher's cumulative Merkle root, as Satori's
///         SatoriMerkle. 6 decimals, so one unit is the ledger's micro-VOUCH.
///
/// THE CURVE: Bancor's, at a reserve ratio of 1/2. R is the asset held for
/// VOUCH, S the VOUCH in existence; the price is 2R/S and a trade keeps R/S²:
///
///     buy:  S' = S·√((R + spent)/R)        sell: R' = R·(S'/S)²
///
/// From nothing (or no R) it is Coined's line (coined's contracts/src/Curve.sol)
/// with no virtual reserve, R = S²/D: the first $100 buys 1,000 VOUCH, and four
/// times the money in doubles the price. A burn takes VOUCH out and leaves R,
/// so it raises the price for every holder, where a curve by supply alone would
/// strand the burned VOUCH's dollars; a mint lowers it. Selling all of S pays
/// all of R, so whoever holds VOUCH can always sell out.
contract Vouch is ERC20 {
    /// R = S²/D on the line from nothing: $100 (1e8 asset units) buys 1,000 VOUCH (1e9 units).
    uint256 public constant D = 1e10;

    /// What VOUCH is bought with, fixed at deploy: USDC, 6 decimals.
    IERC20 public immutable asset;
    /// The asset held for VOUCH, R.
    uint256 public reserve;

    address public publisher;
    address public pendingPublisher;

    /// What each address is owed in all: StandardMerkleTree leaves of (address, uint256).
    bytes32 public root;
    /// Totals so far: deposited here (by deposit or a buy into the bank), and as the
    /// publisher last posted them, minted, burned and owed out.
    uint256 public deposited;
    uint256 public minted;
    uint256 public burned;
    uint256 public owed;
    mapping(address => uint256) public claimed;

    event Bought(address indexed by, bytes32 indexed identity, uint256 spent, uint256 gained, uint256 reserve, uint256 supply);
    event Sold(address indexed by, uint256 units, uint256 paid, uint256 reserve, uint256 supply);
    event Deposited(bytes32 indexed identity, address indexed from, uint256 amount);
    event Published(bytes32 root, uint256 owed, uint256 minted, uint256 burned);
    event Claimed(address indexed account, uint256 owed, uint256 paid);
    event PublisherNamed(address indexed publisher, address indexed next);
    event PublisherSet(address indexed publisher);

    error BadInput();
    error Unauthorized();
    error NotDeposited();
    error Slippage();
    error PaymentFailed();
    error Fell();
    error PastBurned(uint256 minted, uint256 burned);
    error Unbacked(uint256 out, uint256 came);
    error InvalidProof();
    error NothingToClaim();

    constructor(IERC20 asset_, address publisher_) ERC20("Vouch", "VOUCH") {
        if (address(asset_) == address(0) || publisher_ == address(0)) revert BadInput();
        asset = asset_;
        publisher = publisher_;
        emit PublisherSet(publisher_);
    }

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    /// A VOUCH's price now in the asset's units, 2R/S; 0 while there is none.
    function price() external view returns (uint256) {
        uint256 s = totalSupply();
        return s == 0 ? 0 : 2 * reserve * 1e6 / s;
    }

    /// The VOUCH `spend` buys now, and what of spend it takes.
    function quoteBuy(uint256 spend) external view returns (uint256 gained, uint256 cost) {
        return _purchase(reserve, totalSupply(), spend);
    }

    /// What selling `units` of VOUCH pays now.
    function quoteSell(uint256 units) external view returns (uint256) {
        uint256 s = totalSupply();
        if (units > s) revert BadInput();
        return _sale(reserve, s, units);
    }

    /// VOUCH for up to `spend` of the asset, at least `minGained` of it: to the buyer's
    /// wallet, or with an identity (its Nostr key) into the bank for it, a deposit the
    /// ledger credits. It takes only what the VOUCH costs.
    function buy(bytes32 identity, uint256 spend, uint256 minGained)
        external
        returns (uint256 gained, uint256 cost)
    {
        if (spend == 0) revert BadInput();
        (gained, cost) = _purchase(reserve, totalSupply(), spend);
        if (gained == 0 || gained < minGained) revert Slippage();
        reserve += cost;
        if (identity == 0) {
            _mint(msg.sender, gained);
        } else {
            deposited += gained;
            _mint(address(this), gained);
            emit Deposited(identity, msg.sender, gained);
        }
        emit Bought(msg.sender, identity, cost, gained, reserve, totalSupply());
        if (!asset.transferFrom(msg.sender, address(this), cost)) revert PaymentFailed();
    }

    /// `units` of the seller's VOUCH burned, and the asset they fetch paid, at least `minPaid`.
    function sell(uint256 units, uint256 minPaid) external returns (uint256 paid) {
        if (units == 0) revert BadInput();
        uint256 s = totalSupply();
        _burn(msg.sender, units);
        paid = _sale(reserve, s, units);
        if (paid < minPaid) revert Slippage();
        reserve -= paid;
        emit Sold(msg.sender, units, paid, reserve, totalSupply());
        if (!asset.transfer(msg.sender, paid)) revert PaymentFailed();
    }

    /// VOUCH into the bank for an identity, its Nostr key, which the ledger credits.
    function deposit(bytes32 identity, uint256 amount) external {
        if (identity == 0 || amount == 0) revert BadInput();
        deposited += amount;
        _transfer(msg.sender, address(this), amount);
        emit Deposited(identity, msg.sender, amount);
    }

    /// The ledger's totals so far and the root of what each address is owed in
    /// all; the difference minted into the bank and burned from it. New VOUCH
    /// never passes what was burned, so there is never more than was bought.
    function publish(bytes32 root_, uint256 owed_, uint256 minted_, uint256 burned_) external {
        if (msg.sender != publisher) revert Unauthorized();
        if (owed_ < owed || minted_ < minted || burned_ < burned) revert Fell();
        if (minted_ > burned_) revert PastBurned(minted_, burned_);
        if (owed_ + burned_ > deposited + minted_) revert Unbacked(owed_ + burned_, deposited + minted_);
        uint256 mint = minted_ - minted;
        uint256 burn = burned_ - burned;
        (root, owed, minted, burned) = (root_, owed_, minted_, burned_);
        if (mint > 0) _mint(address(this), mint);
        if (burn > 0) _burn(address(this), burn);
        emit Published(root_, owed_, minted_, burned_);
    }

    /// What account's leaf adds to what it has claimed, paid to account; anyone may call it.
    function claim(address account, uint256 total, bytes32[] calldata proof) external {
        bytes32 leaf = keccak256(bytes.concat(keccak256(abi.encode(account, total))));
        if (!MerkleProof.verifyCalldata(proof, root, leaf)) revert InvalidProof();
        uint256 paid = claimed[account];
        if (total <= paid) revert NothingToClaim();
        claimed[account] = total;
        _transfer(address(this), account, total - paid);
        emit Claimed(account, total, total - paid);
    }

    /// The publisher names the next, who takes over by accepting, so a mistyped
    /// address can never take the role (Satori's audit LA-1); address(0) cancels.
    function namePublisher(address next) external {
        if (msg.sender != publisher) revert Unauthorized();
        pendingPublisher = next;
        emit PublisherNamed(publisher, next);
    }

    function acceptPublisher() external {
        if (msg.sender != pendingPublisher || msg.sender == address(0)) revert Unauthorized();
        publisher = msg.sender;
        pendingPublisher = address(0);
        emit PublisherSet(msg.sender);
    }

    /// VOUCH sent here other than by deposit would be credited to no one.
    function _update(address from, address to, uint256 value) internal override {
        if (to == address(this) && from != address(0) && msg.sig != this.deposit.selector) {
            revert NotDeposited();
        }
        super._update(from, to, value);
    }

    /// A buy of up to spend from R and S: the VOUCH gained rounded down, and its cost, the
    /// R it makes rounded up, so a buy never pays less than the curve, nor more than spend.
    /// With no S or no R there is no ratio to keep: the line from nothing.
    function _purchase(uint256 r, uint256 s, uint256 spend) private pure returns (uint256 gained, uint256 cost) {
        if (s == 0 || r == 0) {
            gained = _sqrt(spend * D);
            cost = _ceilDiv(gained * gained, D);
        } else {
            uint256 s2 = _sqrt(s * s * (r + spend) / r);
            gained = s2 - s;
            cost = _ceilDiv(r * s2 * s2, s * s) - r;
        }
    }

    /// A sale of units from R and S: R less the R left, that rounded up, so a sale never
    /// takes more than the curve.
    function _sale(uint256 r, uint256 s, uint256 units) private pure returns (uint256) {
        return r - _ceilDiv(r * (s - units) * (s - units), s * s);
    }

    function _ceilDiv(uint256 a, uint256 b) private pure returns (uint256) {
        return (a + b - 1) / b;
    }

    /// Coined's Curve.sqrt: Babylonian, rounding down, started from an upper bound on the root.
    function _sqrt(uint256 x) private pure returns (uint256 z) {
        if (x == 0) return 0;
        uint256 b = x;
        uint256 bits;
        if (b >= 1 << 128) { b >>= 128; bits += 128; }
        if (b >= 1 << 64) { b >>= 64; bits += 64; }
        if (b >= 1 << 32) { b >>= 32; bits += 32; }
        if (b >= 1 << 16) { b >>= 16; bits += 16; }
        if (b >= 1 << 8) { b >>= 8; bits += 8; }
        if (b >= 1 << 4) { b >>= 4; bits += 4; }
        if (b >= 1 << 2) { b >>= 2; bits += 2; }
        if (b >= 2) bits += 1;
        z = 1 << ((bits + 2) / 2);
        uint256 y = (x / z + z) / 2;
        while (y < z) {
            z = y;
            y = (x / y + y) / 2;
        }
    }
}
