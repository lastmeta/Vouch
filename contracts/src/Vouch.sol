// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ERC20} from "openzeppelin/token/ERC20/ERC20.sol";
import {MerkleProof} from "openzeppelin/utils/cryptography/MerkleProof.sol";

/// @title Vouch
/// @notice VOUCH, Vouch's token, and the bank that holds the ledger's VOUCH
///         (docs/design/ECONOMICS.md, "VOUCH"). The money sits here while its
///         moves are Nostr events the ledger reads: VOUCH comes in by deposit,
///         new VOUCH is minted within the emission, and it goes out by claims
///         against the publisher's cumulative Merkle root, as Satori's
///         SatoriMerkle. 6 decimals, so one unit is the ledger's micro-VOUCH.
contract Vouch is ERC20 {
    /// The most a UTC day mints; what a day does not mint carries.
    uint256 public immutable emission;
    /// The most ever minted, the reserve with it.
    uint256 public immutable cap;
    /// Minted at deploy, outside the emission.
    uint256 public immutable reserve;
    /// The UTC day (timestamp / 1 days) the emission starts, as the ledger's day_of.
    uint256 public immutable firstDay;

    address public publisher;
    address public pendingPublisher;

    /// What each address is owed in all: StandardMerkleTree leaves of (address, uint256).
    bytes32 public root;
    /// Totals so far: deposited here, and as the publisher last posted them,
    /// minted by the emission, burned and owed out.
    uint256 public deposited;
    uint256 public minted;
    uint256 public burned;
    uint256 public owed;
    mapping(address => uint256) public claimed;

    event Deposited(bytes32 indexed identity, address indexed from, uint256 amount);
    event Published(bytes32 root, uint256 owed, uint256 minted, uint256 burned);
    event Claimed(address indexed account, uint256 owed, uint256 paid);
    event PublisherNamed(address indexed publisher, address indexed next);
    event PublisherSet(address indexed publisher);

    error BadInput();
    error Unauthorized();
    error NotDeposited();
    error Fell();
    error PastEmission(uint256 mint, uint256 mintable);
    error Unbacked(uint256 out, uint256 came);
    error InvalidProof();
    error NothingToClaim();

    constructor(uint256 emission_, uint256 cap_, uint256 reserve_, address reserveTo, address publisher_)
        ERC20("Vouch", "VOUCH")
    {
        if (publisher_ == address(0) || reserve_ > cap_) revert BadInput();
        emission = emission_;
        cap = cap_;
        reserve = reserve_;
        firstDay = block.timestamp / 1 days;
        publisher = publisher_;
        emit PublisherSet(publisher_);
        if (reserve_ > 0) _mint(reserveTo, reserve_);
    }

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    /// New VOUCH the emission allows now: `emission` a day from firstDay, today's
    /// included, less what it minted, within the cap.
    function mintable() public view returns (uint256) {
        uint256 due = emission * (block.timestamp / 1 days - firstDay + 1) - minted;
        uint256 room = cap - reserve - minted;
        return due < room ? due : room;
    }

    /// VOUCH into the bank for an identity, its Nostr key, which the ledger credits.
    function deposit(bytes32 identity, uint256 amount) external {
        if (identity == 0 || amount == 0) revert BadInput();
        deposited += amount;
        _transfer(msg.sender, address(this), amount);
        emit Deposited(identity, msg.sender, amount);
    }

    /// The ledger's totals so far and the root of what each address is owed in
    /// all; the difference minted into the bank and burned from it.
    function publish(bytes32 root_, uint256 owed_, uint256 minted_, uint256 burned_) external {
        if (msg.sender != publisher) revert Unauthorized();
        if (owed_ < owed || minted_ < minted || burned_ < burned) revert Fell();
        uint256 mint = minted_ - minted;
        if (mint > mintable()) revert PastEmission(mint, mintable());
        if (owed_ + burned_ > deposited + minted_) revert Unbacked(owed_ + burned_, deposited + minted_);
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
}
