function ReceiveSpec = configureReceiveSpec( ...
    numElements, numRcvChannels, transFrequencyMHz, echoDelayWavelengths, c0, ...
    samplingMode, aperturePercentage, startDepthMm, desiredEndDepthMm, ...
    nTransmissions, nRepeats, txrxPeriodUs, tgcGain, tgcControlPoints, nBuffers, ...
    nSamples ...
)
% Configure the EchoFrame receive specification struct.
%
% Parameters
% ----------
% numElements : int
%     Number of transducer elements.
% numRcvChannels : int
%     Number of hardware receive channels.
% transFrequencyMHz : float
%     Transducer center frequency [MHz].
% echoDelayWavelengths : float
%     Delay between the start of the transmit and the peak of an echo from depth 0,
%     as a depth [wavelengths]: the one-way lens correction plus half the pulse peak
%     (`TW.peak`). The receive window starts this much later, so that its first
%     sample is depth 0 for the reconstruction. See `computeEchoDelay`.
% c0 : float
%     Speed of sound [m/s].
% samplingMode : {'BS50BW', 'BS67BW', 'BS100BW', 'NS200BW'}
%     IQ sampling bandwidth mode.
% aperturePercentage : float
%     Receive aperture percentage (0-100).
% startDepthMm : float
%     Start imaging depth [mm].
% desiredEndDepthMm : float
%     Desired end imaging depth [mm]. Actual end depth is rounded up to the
%     nearest multiple of 128 samples.
% nTransmissions : int
%     Number of plane-wave transmit angles per ensemble.
% nRepeats : int
%     Ensemble size (number of full angle sweeps).
% txrxPeriodUs : integer
%     Time between TX/RX events in whole microseconds.
% tgcGain : float
%     TGC gain applied uniformly when tgcControlPoints contains NaN.
% tgcControlPoints : double (1, 8)
%     TGC control points. Set to nan(1, 8) to use uniform tgcGain.
% nBuffers : int
%     Number of receive ping-pong buffers.
% nSamples : int, optional
%     Samples per event to record, in place of the ones the desired end depth gives,
%     as when replaying recorded RF. A positive multiple of 128. The end depth then
%     follows from it.
%
% Returns
% -------
% ReceiveSpec : struct
%     EchoFrame receive specification with all derived depth, sampling,
%     buffer-size, and timing fields populated.
arguments
    numElements (1,1) double
    numRcvChannels (1,1) double
    transFrequencyMHz (1,1) double
    echoDelayWavelengths (1,1) double
    c0 (1,1) double
    samplingMode (1,:) char {mustBeMember(samplingMode, {'BS50BW', 'BS67BW', 'BS100BW', 'NS200BW'})}
    aperturePercentage (1,1) double
    startDepthMm (1,1) double
    desiredEndDepthMm (1,1) double
    nTransmissions (1,1) double
    nRepeats (1,1) double
    txrxPeriodUs (1,1) double {mustBeInteger, mustBePositive}
    tgcGain (1,1) double
    tgcControlPoints (1,8) double
    nBuffers (1,1) double
    nSamples (1,1) double = NaN
end
    ReceiveSpec = struct();

    % Sampling system parameters.
    switch numRcvChannels
        case 64
            ReceiveSpec.nChannels = 128;
        case 128
            ReceiveSpec.nChannels = 128;
        case 256
            if numElements <= 128
                ReceiveSpec.nChannels = 128;
            else
                ReceiveSpec.nChannels = 256;
            end
    end

    ReceiveSpec.isIQ = true;
    ReceiveSpec.Fs_base = transFrequencyMHz * 4e6;
    switch samplingMode
        case 'BS50BW'
            ReceiveSpec.samples_per_wavelength = 1;
        case 'BS67BW'
            ReceiveSpec.samples_per_wavelength = 4/3;
        case 'BS100BW'
            ReceiveSpec.samples_per_wavelength = 2;
        case 'NS200BW'
            ReceiveSpec.samples_per_wavelength = 4;
    end
    ReceiveSpec.Fs_iq = transFrequencyMHz * 1e6 * ReceiveSpec.samples_per_wavelength;
    if strcmp(samplingMode, 'BS67BW')
        % Bandpass sampling has no quadrature decimation after the input filter.
        ReceiveSpec.Fs_base = ReceiveSpec.Fs_iq;
    end
    ReceiveSpec.sampling_mode = samplingMode;

    % Depth and buffer sizing.
    wvc0 = (transFrequencyMHz * 1e6 / c0) * ReceiveSpec.samples_per_wavelength;
    maxAcqLngth = (desiredEndDepthMm - startDepthMm) * 1e-3 * wvc0;

    % VSX only allows nSamples in multiples of 128, so actual end depth differs.
    % The tolerance keeps a depth that is already a whole number of blocks, as the
    % depth control gives, from rounding up to the next one.
    if isnan(nSamples)
        ReceiveSpec.nSamples = ceil(maxAcqLngth / 64 - 1e-9) * 64 * 2;
    elseif nSamples > 0 && mod(nSamples, 128) == 0
        ReceiveSpec.nSamples = nSamples;
    else
        error('effusive:receiveSpec:nSamples', ...
            'nSamples must be a positive multiple of 128, got %g.', nSamples);
    end
    ReceiveSpec.nSamplesIQ = ReceiveSpec.nSamples / 2;
    ReceiveSpec.startDepthMm = startDepthMm;
    ReceiveSpec.desiredEndDepthMm = desiredEndDepthMm;
    ReceiveSpec.actualEndDepthMm = ...
        (ReceiveSpec.nSamples / wvc0 * 1e3) / 2 + startDepthMm;
    ReceiveSpec.startDepthWavelengths = ...
        startDepthMm * 1e-3 * transFrequencyMHz * 1e6 / c0;
    ReceiveSpec.endDepthWavelengths = ...
        ReceiveSpec.actualEndDepthMm * 1e-3 * transFrequencyMHz * 1e6 / c0;
    ReceiveSpec.echoDelayWavelengths = echoDelayWavelengths;

    % Acquisition timing.
    txrxFrameRate = 1e6 / txrxPeriodUs;
    ReceiveSpec.transmitReceiveTimeMus = txrxPeriodUs;
    ReceiveSpec.dopplerSamplingFrequency = txrxFrameRate / nTransmissions;
    ReceiveSpec.acquisitionTime = ...
        ReceiveSpec.transmitReceiveTimeMus * nTransmissions * nRepeats * 1e-6;
    ReceiveSpec.triggerOverheadTime = 1e-3;
    ReceiveSpec.pdiTriggerTime = ceil( ...
        (ReceiveSpec.acquisitionTime + ReceiveSpec.triggerOverheadTime) * 1e3 ...
    );
    ReceiveSpec.requiredProcessingTime = (nRepeats * nTransmissions) / txrxFrameRate;

    % Remaining acquisition parameters.
    ReceiveSpec.aperturePercentage = aperturePercentage;
    ReceiveSpec.nTransmissions = nTransmissions;
    ReceiveSpec.nRepeats = nRepeats;
    ReceiveSpec.nBuffers = nBuffers;
    ReceiveSpec.tgcGain = tgcGain;
    ReceiveSpec.tgcControlPoints = tgcControlPoints;
    ReceiveSpec.apodization = effusive.sequences.calculateApertureApodization( ...
        numElements, aperturePercentage, 0.2 ...
    );
end
