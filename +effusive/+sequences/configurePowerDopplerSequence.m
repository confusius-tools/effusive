function sequence = configurePowerDopplerSequence(probeName, options)
% Configure a Power Doppler plane wave sequence for a given transducer.
%
% This function configures all Verasonics and EchoFrame structures needed
% for Power Doppler imaging. It automatically sets up the transducer based
% on the probe name using VSX's computeTrans function. The EchoFrame specs are
% complete and validated, ready for `echoframe_mex('init', ...)`.
%
% Parameters
% ----------
% probeName : {'L22-14v', 'L35-16vX', 'MiniProbe'}
%     Probe identifier. Must be one of:
%     - `'L22-14v'`: L22-14v linear array (15.625 MHz default)
%     - `'L35-16vX'`: L35-16vX linear array (28 MHz default)
%     - `'MiniProbe'`: Custom Cortexlab mini probe
% txrxPeriodUs : integer, default: 67
%     Time between TX/RX events in whole microseconds, as the sequencer takes it
%     in `timeToNextAcq` (10 to 4,190,000). The realized frame rate before angle
%     compounding is `1e6 / txrxPeriodUs` Hz.
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% transmitPulseLength : int, default: 3
%     Pulse length in half cycles.
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% transmitFrequency : float, default: NaN
%     Transmit frequency [MHz]. Set to NaN to use probe-specific default
%     from VSX (15.625 MHz for L22-14v, 28 MHz for L35-16vX).
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% maxHighVoltage : float, default: NaN
%     Maximum high voltage [V]. Set to NaN to use probe-specific default
%     from VSX (25 V for L22-14v/L35-16vX, 15 V for MiniProbe).
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% transmitAperturePercentage : float, default: 100
%     Transmit aperture percentage (0-100).
%
%     !!! danger
%         This parameter affects acoustic safety. Reducing aperture reduces
%         output power but changing it requires acoustic safety assessment.
%
% receiveAperturePercentage : float, default: 100
%     Receive aperture percentage (0-100).
%     Less critical for acoustic safety than transmit aperture.
%
% startDepthMm : float, default: 0
%     Starting imaging depth [mm].
% desiredEndDepthMm : float, default: 12
%     Desired end imaging depth [mm].
% nTransmissions : int, default: 30
%     Number of plane wave angles for compounding.
% nRepeats : int, default: 300
%     Ensemble size for Power Doppler calculation.
% planewaveOpeningAngle : float, default: 20
%     Total steering angle range for plane waves [degrees].
% c0 : float, default: 1510
%     Speed of sound assumption [m/s].
% samplingMode : char, default: 'BS100BW'
%     Sampling mode. Must be one of:
%
%     - `'BS50BW'`: 50% bandwidth of the demodulation frequency
%     - `'BS67BW'`: 67% bandwidth.
%     - `'BS100BW'`: 100% bandwidth.
%     - `'NS200BW'`: 200% bandwidth.
%
% tgcGain : float, default: 900
%     Time gain compensation gain.
% extraVoxelsX : int, default: 128
%     Extra voxels in X dimension for reconstruction.
%     Should ideally be a power of two.
% extraVoxelsZ : int, default: 0
%     Extra voxels in Z dimension for reconstruction.
%     Should ideally be a power of two.
% svdRejectHighPercentage : float, default: 40
%     Percentage of singular vectors from tissue subspace to remove.
% svdRejectLowPercentage : float, default: 1
%     Percentage of singular vectors from noise subspace to remove.
% initialTransmitVoltage : float, default: 1.6
%     Initial transmit voltage [V].
% zerosEndWavelengths : float, default: 3
%     Number of wavelengths to zero at the end of the TGC vector.
% nBuffers : int, default: 4
%     Depth of the Verasonics receive ring (number of RF ensembles held in host
%     memory). It also sets the RF write-queue depth in EchoFrame: an ensemble
%     handed to the asynchronous writer stays in the ring until it has been
%     written, so a deeper ring lets the disk fall behind for longer without
%     stalling the hardware. Host memory use is `nBuffers` times the RF ensemble
%     size. Must be at least 2. Fewer are used when the ring would pass 4 GiB, and
%     the depth is rounded down to an even number, as VSX requires.
% nSamples : int, default: NaN
%     Samples per event to record in place of the ones `desiredEndDepthMm` gives, as
%     when replaying recorded RF (`simulateMode = 2`). NaN derives them from the depth.
% hasTimeTags : logical, default: true
%     Whether the RF carries hardware time tags for EchoFrame to check. Only real
%     hardware tags its RF.
%
% Returns
% -------
% sequence : struct
%     Complete sequence configuration containing all Verasononics and
%     EchoFrame structures:
%     - Trans : Transducer configuration
%     - Resource : System resource configuration
%     - TX : Transmit beamforming structures
%     - TW : Transmit waveform
%     - Receive : Receive beamforming structures
%     - TGC : Time gain compensation
%     - SeqControl : Sequence control commands
%     - Event : Event sequence definition
%     - Process : External processing functions
%     - RcvProfile : Receive profile settings
%     - TPC : Transmit power control
%     - ProbeSpec : EchoFrame probe specifications
%     - TransmitSpec : EchoFrame transmit specifications
%     - ReceiveSpec : EchoFrame receive specifications
%     - ReconSpec : EchoFrame reconstruction specifications
%     - PDISpec : EchoFrame power Doppler specifications
arguments
    probeName (1, :) char {mustBeMember(probeName, {'L22-14v', 'L35-16vX', 'MiniProbe'})}
    options.txrxPeriodUs (1, 1) double {mustBeInteger, mustBeInRange(options.txrxPeriodUs, 10, 4190000)} = 67
    options.transmitPulseLength (1, 1) double = 3
    options.transmitFrequency (1, 1) double = NaN
    options.maxHighVoltage (1, 1) double = NaN
    options.transmitAperturePercentage (1, 1) double = 100
    options.receiveAperturePercentage (1, 1) double = 100
    options.startDepthMm (1, 1) double = 0
    options.desiredEndDepthMm (1, 1) double = 12
    options.nTransmissions (1, 1) double = 30
    options.nRepeats (1, 1) double = 300
    options.planewaveOpeningAngle (1, 1) double = 20
    options.c0 (1, 1) double = 1510
    options.samplingMode (1, :) char {mustBeMember(options.samplingMode, {'BS50BW', 'BS67BW', 'BS100BW', 'NS200BW'})} = 'BS100BW'
    options.tgcGain (1, 1) double = 900
    options.tgcControlPoints (1, 8) double = nan(1, 8)
    options.extraVoxelsX (1, 1) double = 128
    options.extraVoxelsZ (1, 1) double = 0
    options.svdRejectHighPercentage (1, 1) double = 40
    options.svdRejectLowPercentage (1, 1) double = 1
    options.initialTransmitVoltage (1, 1) double = 1.6
    options.zerosEndWavelengths (1, 1) double = 3
    options.nBuffers (1, 1) double {mustBeInteger, mustBeGreaterThanOrEqual(options.nBuffers, 2)} = 4
    options.nSamples (1, 1) double = NaN
    options.hasTimeTags (1, 1) logical = true
end

    % Transducer setup.
    switch probeName
        case {'L22-14v', 'L35-16vX'}
            % Use VSX computeTrans for standard Verasonics probes.
            Trans = computeTrans(struct(name=probeName, units='mm'));
            % computeTrans gives the lens as a path in tissue at the speed of sound
            % of the base-workspace `Resource`, or 1540 m/s without one. The lens
            % delay is a fixed time, so rescale that path to c0.
            % shortcut: VSX gives some lenses as a fixed path (0.1 mm on the
            % L35-16vX), assumed here to hold at that speed too; the error is
            % under 0.01 mm, so revisit only for a probe with a thick fixed lens.
            Trans.lensCorrection = Trans.lensCorrection * options.c0 / computeTransSoundSpeed();
        case 'MiniProbe'
            % MiniProbe requires manual configuration with custom mapping.
            Trans = effusive.sequences.configureMiniProbeTransducer();
    end

    if ~isnan(options.transmitFrequency)
        % Keep both field spellings in sync: Verasonics structs use `frequency`
        % throughout this codebase, while some scripts also populate `Frequency`.
        Trans.frequency = options.transmitFrequency;
        Trans.Frequency = options.transmitFrequency;
    end

    if ~isnan(options.maxHighVoltage)
        Trans.maxHighVoltage = options.maxHighVoltage;
    end

    % The sequencer only takes whole microseconds, so the realized rate follows from
    % the period and is the rate the specs and the saved metadata carry.
    txrxFrameRate = 1e6 / options.txrxPeriodUs;

    % EchoFrame transmit and receive specifications.
    TransmitSpec = effusive.sequences.configureTransmitSpec( ...
        Trans.numelements, ...
        txrxFrameRate, ...
        options.transmitPulseLength, ...
        options.transmitAperturePercentage, ...
        options.planewaveOpeningAngle, ...
        options.c0 ...
    );

    % Transmit waveform. The receive window starts at the echo delay it causes.
    TW = effusive.sequences.configureTransmitWaveform( ...
        Trans.frequency * 1e6, TransmitSpec.transmitPulseLength ...
    );
    echoDelayWavelengths = effusive.sequences.computeEchoDelay(Trans, TW, options.c0);

    % numRcvChannels is a Vantage hardware constant, also set in configureResource.
    numRcvChannels = 128;
    ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
        Trans.numelements, ...
        numRcvChannels, ...
        Trans.frequency, ...
        echoDelayWavelengths, ...
        options.c0, ...
        options.samplingMode, ...
        options.receiveAperturePercentage, ...
        options.startDepthMm, ...
        options.desiredEndDepthMm, ...
        options.nTransmissions, ...
        options.nRepeats, ...
        options.txrxPeriodUs, ...
        options.tgcGain, ...
        options.tgcControlPoints, ...
        options.nBuffers, ...
        options.nSamples ...
    );

    % The Vantage never completes a transfer into the receive buffer past 4 GiB: the
    % acquisition stalls on the frame that crosses it. Keep the whole ring below, with
    % an even number of frames, as VSX requires (or 1, which the ring cannot use).
    rfBytes = ReceiveSpec.nSamples * ReceiveSpec.nTransmissions * ReceiveSpec.nRepeats ...
        * numRcvChannels * 2;  % int16.
    fit = min(options.nBuffers, floor(2^32 / rfBytes));
    ReceiveSpec.nBuffers = max(2, 2 * floor(fit / 2));

    % System resource configuration (requires ReceiveSpec for buffer sizing).
    Resource = effusive.sequences.configureResource(ReceiveSpec, options.c0);
    effusive.sequences.assertReceiveBufferFits(Resource);

    % Image reconstruction specification.
    ReconSpec = struct( ...
        nDims=2, ...
        extra_voxels_z=options.extraVoxelsZ, ...
        extra_voxels_x=options.extraVoxelsX, ...
        svdRejectHighPercentage=options.svdRejectHighPercentage, ...
        svdRejectLowPercentage=options.svdRejectLowPercentage, ...
        c0=options.c0, ...
        samples_per_wavelength=ReceiveSpec.samples_per_wavelength ...
    );

    % Transducer-derived probe specification.
    ProbeSpec = struct( ...
        Fc=Trans.frequency * 1e6, ...
        pitchX=Trans.spacingMm * 1e-3, ...
        pitchY=0, ...
        useOuterElements=true ...
    );

    % System receive profile.
    if strcmp(probeName, 'L35-16vX')
        RcvProfile = struct( ...
            LnaZinSel=30, ...
            AntiAliasCutoff=20, ...
            LnaGain=15, ...
            PgaGain=24 ...
        );
    else
        RcvProfile = struct( ...
            LnaZinSel=15, ...
            AntiAliasCutoff=35, ...
            LnaGain=18, ...
            PgaGain=30 ...
        );
    end

    % Transmit beam steering.
    TX = effusive.sequences.configureTransmitBeams( ...
        TransmitSpec, Trans, Resource, ReceiveSpec ...
    );

    % Receive structure.
    Receive = effusive.sequences.configureReceive(Trans.frequency, ReceiveSpec);

    % Time gain compensation.
    TGC = effusive.sequences.configureTGC(ReceiveSpec, Trans);

    % TGC vector for EchoFrame.
    ReconSpec = effusive.sequences.configureTGCVector( ...
        ReconSpec, ReceiveSpec, zerosEndWavelengths=options.zerosEndWavelengths ...
    );

    % External processing functions.
    Process = effusive.sequences.getCommonProcessFunctions();

    % Sequence control.
    SeqControl = effusive.sequences.getCommonSequenceControl( ...
        ReceiveSpec.transmitReceiveTimeMus ...
    );

    % Event sequence.
    [Event, SeqControl, triggerOutEventIndex] = effusive.sequences.configurePowerDopplerEvents( ...
        ReceiveSpec.nBuffers, ReceiveSpec.nRepeats, ReceiveSpec.nTransmissions, SeqControl ...
    );

    % Transmit power control. Refuse a start voltage above the probe's limit rather than
    % trust VSX to clamp it.
    if ~isfinite(options.initialTransmitVoltage) ...
            || options.initialTransmitVoltage > Trans.maxHighVoltage
        error('effusive:sequences:voltageAboveLimit', ...
            'Transmit voltage %g V is above the %g V limit of the %s.', ...
            options.initialTransmitVoltage, Trans.maxHighVoltage, probeName);
    end
    TPC = effusive.sequences.configureTPC(options.initialTransmitVoltage);

    % EchoFrame specs: completed from the VSX structs, then validated and cast.
    ReceiveSpec.hasTimeTags = options.hasTimeTags;
    [ProbeSpec, TransmitSpec, ReceiveSpec] = effusive.echoframe.translateVsxToEchoFrameStructs( ...
        Resource, Trans, TX, Receive, ProbeSpec, TransmitSpec, ReceiveSpec ...
    );
    ReconSpec.cropBF = logical(false);
    ReconSpec.croppingROI = [0; 128; 0; 128];
    ReconSpec.method = 'Fourier';
    % The BF stream is the beamformed IQ output of EchoFrame: complex single
    % (8 bytes per element), unlike the int16 RF input.
    ReconSpec.bfDataType = 'complex single';
    ReconSpec.filterFrequencies = logical(false);
    ReconSpec.getBF = logical(true);
    ReconSpec.getPDI = logical(true);
    ReconSpec.nBuffers = ReceiveSpec.nBuffers;
    [ProbeSpec, ReceiveSpec, ReconSpec] = effusive.echoframe.initializeImageReconstruction( ...
        ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec ...
    );
    PDISpec = struct( ...
        ensembleSize=ReceiveSpec.nRepeats, ...
        threshold=single(0.4), ...
        lowerThreshold=single(0), ...
        shiftSize=ReceiveSpec.nRepeats, ...
        cropPDI=logical(false), ...
        svdMethod='Covariance' ...
    );
    [ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec, PDISpec] = ...
        effusive.echoframe.validateEchoFrameStructs( ...
            ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec, PDISpec ...
        );
    % One speed of sound sets the receive window, the transmit delays and the
    % reconstruction. Fail here rather than compound the angles inconsistently.
    effusive.echoframe.assertSoundSpeedConsistent(Resource, TransmitSpec, ReconSpec);

    sequence = struct( ...
        Trans=Trans, ...
        Resource=Resource, ...
        TX=TX, ...
        TW=TW, ...
        Receive=Receive, ...
        TGC=TGC, ...
        SeqControl=SeqControl, ...
        Event=Event, ...
        triggerOutEventIndex=triggerOutEventIndex, ...
        Process=Process, ...
        RcvProfile=RcvProfile, ...
        TPC=TPC, ...
        ProbeSpec=ProbeSpec, ...
        TransmitSpec=TransmitSpec, ...
        ReceiveSpec=ReceiveSpec, ...
        ReconSpec=ReconSpec, ...
        PDISpec=PDISpec ...
    );
end

function c = computeTransSoundSpeed()
% Return the speed of sound that `computeTrans` used [m/s].
%
% This mirrors how `computeTrans` (Vantage `Utilities/computeTrans.m`) picks it:
% `Resource.Parameters.speedOfSound` from the base workspace, or 1540 m/s.
%
% Returns
% -------
% c : double
%     Speed of sound [m/s].
    c = 1540;
    if evalin('base', ['exist(''Resource'', ''var'') && isfield(Resource, ''Parameters'') ' ...
            '&& isfield(Resource.Parameters, ''speedOfSound'')'])
        c = evalin('base', 'Resource.Parameters.speedOfSound');
    end
end
